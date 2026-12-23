"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { startOfDay, endOfDay, parseISO } from "date-fns";
import { getPost, listPosts } from "@/services/posts";
import { getScheduledCounts, listRowsForPosts } from "@/services/scheduled-posts";
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext";
import { isComposerOpen } from "@/components/post/composerChannels";
import { onPostChanged } from "@/lib/postChanged";
import { useClientReviewChanged, type ClientReviewChange } from "@/lib/calendarFeedEvents"
import { hasInFlightDelivery, isInFlightRow } from "@/components/post/scheduleRowInsight";
import type { Post } from "@/types/post";
import type { ScheduledCounts, ScheduledPost } from "@/types/scheduled-post";
import { listQueryOf, type DraftFilters } from "./useDraftFilters";

type TabValue = DraftFilters["statusParam"];
const SCHEDULED_PAGE_SIZE = 50;
const DEFAULT_PAGE_SIZE = 20;
const DELIVERY_POLL_MS = 5000;

/**
 * The next page appended to the loaded list, without a post the list already
 * holds: a focus deep-link pulls a post from a later page to the top, and that
 * page then brings it again (two cards, one React key ).
 */
export function appendPage(loaded: Post[], page: Post[]): Post[] {
  const ids = new Set(loaded.map((p) => p.id))
  const fresh = page.filter((p) => !ids.has(p.id))
  return fresh.length ? [...loaded, ...fresh] : loaded
}

type ReviewSummary = NonNullable<Post["clientReview"]>
function sameReview(a: ReviewSummary | null | undefined, b: ReviewSummary | null | undefined): boolean {
  if (!a || !b) return !a && !b
  return a.status === b.status && a.changed_since === b.changed_since && (a.decided_at ?? null) === (b.decided_at ?? null)
}

/** Owns the loaded pagination window and refreshes deliveries without replacing it. */
export function useDraftsFeed({ statusParam, filterConnectionId, labelIds, queryParam, dateFrom, dateTo }: DraftFilters) {
  const listStatus: TabValue = statusParam
  const [posts, setPosts] = useState<Post[]>([])
  const [isLoading, setIsLoading] = useState(true)
  const [isRefetching, setIsRefetching] = useState(false)
  const [isLoadingMore, setIsLoadingMore] = useState(false)
  // Show full-page Loader2 only on first load for a tab; filter changes (q,
  // connection) keep the existing grid visible while the new data arrives.
  const loadedStatusRef = useRef<TabValue | null>(null)
  // The query (tab and filters) whose posts are held, and how its latest load
  // ended: a failed one is never an empty list, nor another query's posts.
  const queryKey = JSON.stringify([statusParam, filterConnectionId, labelIds, queryParam, dateFrom, dateTo])
  const heldQueryRef = useRef<string | null>(null)
  const [lastLoad, setLastLoad] = useState<{ query: string; result: "ok" | "stale" | "failed" } | null>(null)
  const [loadMoreFailed, setLoadMoreFailed] = useState(false)
  const [hasMore, setHasMore] = useState(false)
  // The latest list load still on its way (a ref, so an effect in the same
  // commit that started it already sees it — `isRefetching` is a render late),
  // and a count of finished loads, so an effect that waited can run again even
  // when the load changed nothing it reads.
  const loadSeqRef = useRef(0)
  const loadInFlightRef = useRef(false)
  const isListLoadInFlight = useCallback(() => loadInFlightRef.current, [])
  const [listLoads, setListLoads] = useState(0)
  const [nextCursor, setNextCursor] = useState<string | null>(null)

  const [scheduledCounts, setScheduledCounts] = useState<ScheduledCounts | null>(null)
  const [scheduledPostsMap, setScheduledPostsMap] = useState<Map<string, ScheduledPost[]>>(
    () => new Map(),
  )
  // The next-page sentinel, held as state through a callback ref: a tab switch
  // or the first load of a filter unmounts it and mounts a new one, and the
  // observer below must move to the new node even when nothing else changed
  // (All and Drafts open on the same 20 posts, so the same cursor — F6).
  const [loadMoreSentinel, loadMoreRef] = useState<HTMLDivElement | null>(null)
  // Read by the delivery poll: it must refresh what is on screen (every page
  // the user scrolled to) without re-subscribing every time the data changes.
  const loadedPostIdsRef = useRef<string[]>([])
  const scheduledMapRef = useRef(scheduledPostsMap)
  /** Rows that were mid-flight at the last look, to spot the moment they land. */
  const inFlightRowIdsRef = useRef<Set<string>>(new Set())

  useEffect(() => { loadedPostIdsRef.current = posts.map((p) => p.id) }, [posts])
  useEffect(() => { scheduledMapRef.current = scheduledPostsMap }, [scheduledPostsMap])

  /**
   * Rows for exactly the posts on screen. Asking by post id (instead of reading
   * the first page of every row the user has ever had) is what keeps the chips,
   * the delivery context and the archive warnings on cards whose rows would
   * otherwise fall outside a default page.
   */
  const refreshRowsForPosts = useCallback(async (postIds: string[]) => {
    if (postIds.length === 0) return
    try {
      // Every row of these posts (batched under the route's limits, each batch
      // read to its end): a page of 500 left later posts' rows out.
      const rows = await listRowsForPosts(postIds)
      setScheduledPostsMap((prev) => {
        const next = new Map(prev)
        for (const id of postIds) next.set(id, [])
        for (const sp of rows) {
          const existing = next.get(sp.postId)
          if (existing) existing.push(sp)
          else next.set(sp.postId, [sp])
        }
        return next
      })
    } catch {
      // silent
    }
  }, [])

  /**
   * The badge is a server-side count over posts still in the Scheduled tab, so
   * it can never disagree with the list because of a page size. `reminded` is
   * deliberately excluded — the nudge already fired.
   *
   * Deliberately NOT scoped to the account filter: /counts filters the DELIVERY
   * row's account while the list filters the POST's primary account, and those
   * disagree for the normal case of a post owned by @alice delivered to @bob —
   * which is how "1" ended up next to "No scheduled posts for @bob". A global
   * count is the one number that is always true.
   */
  const refreshScheduledCounts = useCallback(async () => {
    try {
      setScheduledCounts(await getScheduledCounts())
    } catch {
      // silent
    }
  }, [])

  const fetchPosts = useCallback(
    (tab: TabValue, cursor?: string) => {
      // Convert the selected local days into UTC instants so "Today" means today
      // in the user's local timezone; the backend filters Post.event_date
      // (Published: when the post went out; Scheduled and Failed: when that
      // delivery goes or went out).
      const { status, delivery } = listQueryOf(tab)
      const apiDateFrom = dateFrom ? startOfDay(parseISO(dateFrom)).toISOString() : undefined
      const apiDateTo = dateTo ? endOfDay(parseISO(dateTo)).toISOString() : undefined
      const limit = delivery ? SCHEDULED_PAGE_SIZE : DEFAULT_PAGE_SIZE
      return listPosts(
        status,
        limit,
        cursor,
        filterConnectionId ?? undefined,
        queryParam || undefined,
        apiDateFrom,
        apiDateTo,
        labelIds,
        delivery,
      )
    },
    [filterConnectionId, labelIds, queryParam, dateFrom, dateTo],
  )

  const loadCurrentView = useCallback(async () => {
    const isFirstLoadForTab = loadedStatusRef.current !== statusParam
    if (isFirstLoadForTab) {
      setIsLoading(true)
      loadedStatusRef.current = statusParam
    } else {
      setIsRefetching(true)
    }
    let loadedIds: string[] = []
    const seq = ++loadSeqRef.current
    loadInFlightRef.current = true
    try {
      const response = await fetchPosts(listStatus)
      if (seq !== loadSeqRef.current) return
      setPosts(response.posts)
      setNextCursor(response.nextCursor)
      setHasMore(response.hasMore)
      setLoadMoreFailed(false)
      heldQueryRef.current = queryKey
      setLastLoad({ query: queryKey, result: "ok" })
      loadedIds = response.posts.map((p) => p.id)
    } catch (err) {
      console.error("Failed to load posts:", err)
      if (seq !== loadSeqRef.current) return
      if (heldQueryRef.current === queryKey) {
        // A refresh that failed keeps what this query showed.
        setLastLoad({ query: queryKey, result: "stale" })
      } else {
        heldQueryRef.current = null
        loadedStatusRef.current = null
        setPosts([])
        setNextCursor(null)
        setHasMore(false)
        setLastLoad({ query: queryKey, result: "failed" })
      }
    } finally {
      if (seq === loadSeqRef.current) {
        loadInFlightRef.current = false
        setListLoads((n) => n + 1)
        setIsLoading(false)
        setIsRefetching(false)
      }
    }
    await Promise.all([refreshRowsForPosts(loadedIds), refreshScheduledCounts()])
  }, [statusParam, listStatus, queryKey, fetchPosts, refreshRowsForPosts, refreshScheduledCounts])

  // A card action can finish after the user has switched tabs or filters.
  // Reload the committed view even when the action retained an earlier callback.
  const latestLoadRef = useRef(loadCurrentView)
  useLayoutEffect(() => { latestLoadRef.current = loadCurrentView }, [loadCurrentView])
  const loadPosts = useCallback(() => latestLoadRef.current(), [])

  const loadMore = useCallback(async () => {
    if (!nextCursor || isLoadingMore || loadInFlightRef.current) return
    const seq = loadSeqRef.current
    setIsLoadingMore(true)
    setLoadMoreFailed(false)
    try {
      const response = await fetchPosts(listStatus, nextCursor)
      if (seq !== loadSeqRef.current) return
      setPosts((prev) => appendPage(prev, response.posts))
      setNextCursor(response.nextCursor)
      setHasMore(response.hasMore)
      await refreshRowsForPosts(response.posts.map((p) => p.id))
    } catch (err) {
      console.error("Failed to load more posts:", err)
      if (seq === loadSeqRef.current) setLoadMoreFailed(true)
    } finally {
      setIsLoadingMore(false)
    }
  }, [nextCursor, isLoadingMore, listStatus, fetchPosts, refreshRowsForPosts])

  // Initial load and reload on tab change
  useEffect(() => {
    // The load's first writes (loading on, its sequence number) belong to the
    // render that asked for the tab: a focus deep-link reads them right after
    // (PostsListMode.test "pulls the post in"); deferring them lost that post.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadCurrentView()
  }, [loadCurrentView])

  // Global publish polling survives modal unmounts and page reloads. Refresh
  // this client-side list even when the original non-serializable callback no
  // longer exists (for example after restoring a batch from localStorage).
  useEffect(() => {
    const handleBatchFinished = () => { void loadCurrentView() }
    window.addEventListener(PUBLISH_BATCH_FINISHED_EVENT, handleBatchFinished)
    return () => window.removeEventListener(PUBLISH_BATCH_FINISHED_EVENT, handleBatchFinished)
  }, [loadCurrentView])

  // A post changed in a chat, another tab or the post window: its card repaints in place, the pages scrolled to kept.
  // One that moved to another status, or is not here, reloads the list — never under an open composer (a card holds
  // it: dropping the card would lose its unsaved edits), nor when it would throw away later pages.
  const postsRef = useRef(posts)
  useEffect(() => { postsRef.current = posts }, [posts])
  useEffect(() => onPostChanged(({ postId }) => {
    const shown = postsRef.current.find((p) => p.id === postId)
    const reload = () => { if (!isComposerOpen()) void loadPosts() }
    if (!shown) {
      if (postsRef.current.length <= DEFAULT_PAGE_SIZE) reload()
      return
    }
    getPost(postId).then((post) => {
      if (post.status !== shown.status) reload()
      else {
        setPosts((curr) => curr.map((p) => (p.id === postId ? { ...p, ...post } : p)))
        void refreshRowsForPosts([postId])
      }
    }, reload)
  }), [loadPosts, refreshRowsForPosts])

  useEffect(() => { void Promise.resolve().then(refreshScheduledCounts) }, [refreshScheduledCounts]);

  // A review made, revoked or re-read in a card's menu or the composer
  // repaints the post's list card at once, as on the grid.
  const absorbReview = useCallback(({ postId, review }: ClientReviewChange) => {
    setPosts((curr) => {
      // The same array back when nothing changed: a re-read that finds the
      // summary as it was repaints nothing.
      const target = curr.find((p) => p.id === postId)
      if (!target || sameReview(target.clientReview, review)) return curr
      return curr.map((p) => {
        if (p.id !== postId) return p
        const next = { ...p }
        if (review) next.clientReview = review
        else delete next.clientReview
        return next
      })
    })
  }, [])
  useClientReviewChanged(absorbReview)

  // Deliveries go out in the background, so the page has to look again: on
  // window focus, and every 5s while a row is mid-flight or just came due —
  // otherwise "Scheduled · 9:00 AM" sits there past its time and a "Posting"
  // spinner spins forever.
  //
  // It refreshes the ROWS and the badge, never the list: reloading page 1 would
  // throw away every page the user scrolled to (and the post a focus deep-link
  // pulled in) every five seconds.
  useEffect(() => {
    const refresh = () => {
      void Promise.all([
        refreshRowsForPosts(loadedPostIdsRef.current),
        refreshScheduledCounts(),
      ])
    }
    const shouldPoll = () => {
      const now = Date.now()
      for (const rows of scheduledMapRef.current.values()) {
        if (hasInFlightDelivery(rows, now)) return true
      }
      return false
    }
    window.addEventListener("focus", refresh)
    const timer = window.setInterval(() => {
      if (shouldPoll()) refresh()
    }, DELIVERY_POLL_MS)
    return () => {
      window.removeEventListener("focus", refresh)
      window.clearInterval(timer)
    }
  }, [refreshRowsForPosts, refreshScheduledCounts])

  // A delivery that was in flight and no longer is means the post itself may
  // have left this tab (published → Archive), and rows alone can't say that —
  // so that transition, and only it, re-reads the list.
  useEffect(() => {
    const now = Date.now()
    const inFlight = new Set<string>()
    for (const rows of scheduledPostsMap.values()) {
      for (const row of rows) {
        if (isInFlightRow(row, now)) inFlight.add(row.id)
      }
    }
    const settled = [...inFlightRowIdsRef.current].some((id) => !inFlight.has(id))
    inFlightRowIdsRef.current = inFlight
    if (settled) void loadCurrentView()
  }, [scheduledPostsMap, loadCurrentView])

  // Infinite scroll: watch the sentinel that is on screen. Re-armed on every
  // finished list load too (`listLoads`): a scroll that landed while the load
  // was in flight was refused by loadMore, and a sentinel still in view fires
  // again only when a new observer first looks at it. A page that failed waits
  // for its Retry: a new observer would ask for it again at once, without end.
  useEffect(() => {
    if (!loadMoreSentinel || !hasMore || isLoadingMore || loadMoreFailed) return

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting) void loadMore()
      },
      { threshold: 0.1 }
    )

    observer.observe(loadMoreSentinel)
    return () => observer.disconnect()
  }, [loadMoreSentinel, hasMore, isLoadingMore, loadMoreFailed, loadMore, listLoads])

  const lastResult = lastLoad?.query === queryKey ? lastLoad.result : null
  return { posts, setPosts, isLoading, isRefetching, isLoadingMore, hasMore,
    /** The open query could not be read and nothing of it is held. */
    loadError: lastResult === "failed",
    /** `posts` is what the server last answered for the open query. */
    isCurrent: lastResult === "ok" && !isLoading && !isRefetching,
    loadMore, loadMoreFailed, loadMoreRef, scheduledPostsMap, scheduledCounts, loadPosts, refreshRowsForPosts, isListLoadInFlight, listLoads };
}

export type DraftsFeed = ReturnType<typeof useDraftsFeed>;
