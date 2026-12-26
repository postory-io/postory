"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { duplicatePost, getPost } from "@/services/posts";
import { ApiError } from "@/services/api";
import { focusRunGuard, resolveFocusAction } from "@/components/post/postFocusResolution";
import { postsListUrl } from "@/lib/postsListUrl";
import type { Post } from "@/types/post";
import { stripFocusParam as stripAddressFocus } from "../useCalendarFocus";
import { listQueryOf, listTabOf, type DraftFilters } from "./useDraftFilters";
import type { DraftsFeed } from "./useDraftsFeed";

/** How long an opened post is kept in view after it is shown, and after each page that loads around it. */
const FOLLOW_MS = 5_000;

/** URL entry points reuse the existing focus policy and async run guard. */
export function useDraftDeepLinks(filters: DraftFilters, feed: DraftsFeed) {
  const intl = useIntl();
  const { searchParams, statusParam, focusParam, repurposeParam, filterConnectionId, handleSelectFilterConnection } = filters;
  const { posts, setPosts, isLoading, isRefetching, isLoadingMore, loadError, refreshRowsForPosts, isListLoadInFlight, listLoads } = feed;
  const [focusedPostId, setFocusedPostId] = useState<string | null>(null)
  const focusHandledRef = useRef<string | null>(null)
  // A Retry after a failed read runs the same link again.
  const [attempt, setAttempt] = useState(0)
  const focusTimerRef = useRef<number | null>(null)
  /** The post a focus deep-link resolved to, so a tab switch doesn't refetch it. */
  const resolvedFocusRef = useRef<{ id: string; post: Post } | null>(null)
  const repurposeHandledRef = useRef<string | null>(null)

  const [isAddOpen, setIsAddOpen] = useState(false)
  const [initialPostContent, setInitialPostContent] = useState<string | undefined>(undefined)
  const [repurposedPost, setRepurposedPost] = useState<Post | undefined>(undefined)
  const stripFocusParam = useCallback(() => {
    const sp = new URLSearchParams(searchParams.toString())
    if (!sp.has("focus")) return
    sp.delete("focus")
    window.history.replaceState(null, "", postsListUrl(sp))
  }, [searchParams])

  // A post past the first page is put in its own day, and the pages before that day then load above it: it is
  // brought back to the middle after each, until the user scrolls or FOLLOW_MS passes with no page loading.
  const followRef = useRef<{ id: string; until: number } | null>(null)
  useLayoutEffect(() => {
    if (!isLoadingMore) return
    const follow = followRef.current
    // However slow this page is, the post is still followed when it lands (the cleanup, before the effect below).
    if (follow && Date.now() <= follow.until) follow.until = Infinity
    return () => { if (followRef.current) followRef.current.until = Date.now() + FOLLOW_MS }
  }, [isLoadingMore])
  useLayoutEffect(() => {
    const follow = followRef.current
    if (!follow) return
    if (Date.now() > follow.until) followRef.current = null
    else document.getElementById(`post-${follow.id}`)?.scrollIntoView({ block: "center" })
  }, [posts])
  useEffect(() => {
    const letGo = () => { followRef.current = null }
    const own = ["wheel", "touchstart", "pointerdown", "keydown"] as const
    own.forEach((name) => window.addEventListener(name, letGo, { passive: true, capture: true }))
    return () => own.forEach((name) => window.removeEventListener(name, letGo, { capture: true }))
  }, [])

  const pulsePost = useCallback((id: string) => {
    setFocusedPostId(id)
    followRef.current = { id, until: Date.now() + FOLLOW_MS }
    const pulledIn = resolvedFocusRef.current?.id === id
    if (focusTimerRef.current) window.clearTimeout(focusTimerRef.current)
    focusTimerRef.current = window.setTimeout(() => setFocusedPostId(null), 3000)
    requestAnimationFrame(() => {
      document.getElementById(`post-${id}`)?.scrollIntoView({ behavior: pulledIn ? "auto" : "smooth", block: "center" })
    })
  }, [])

  useEffect(() => () => { if (focusTimerRef.current) window.clearTimeout(focusTimerRef.current) }, [])

  /**
   * Deep-link `?focus=<id>`: alerts, the bell, Telegram, email and the calendar
   * all decide the tab when the alert is written, and the account filter
   * persists across sessions — so the post is often not in the loaded list. Ask
   * the server what the post is and go to it: switch tab, drop the filter, or
   * pull it in from a later page. Never fail silently.
   */
  useEffect(() => {
    // A second click on the same alert must re-focus, so forget the handled id
    // the moment the param is gone.
    if (!focusParam) {
      focusHandledRef.current = null
      return
    }
    if (focusHandledRef.current === focusParam) return
    // A list load in flight (the account filter just changed — e.g. dropped
    // below for this very post) replaces the list when it lands: wait for it,
    // or the post prepended now is gone again. Its end (`listLoads`) re-runs
    // this effect.
    // A list that failed to load waits for its Retry.
    if (isLoading || isRefetching || loadError || isListLoadInFlight()) return

    const id = focusParam
    focusHandledRef.current = id

    if (posts.some((p) => p.id === id)) {
      pulsePost(id)
      stripFocusParam()
      return
    }

    let cancelled = false
    const run = focusRunGuard(focusHandledRef, id)
    void (async () => {
      const cached = resolvedFocusRef.current
      let target: Post
      try {
        target = cached?.id === id ? cached.post : await getPost(id)
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
          toast.error(intl.formatMessage({ id: "drafts.focus.not_found", defaultMessage: "That post no longer exists" }))
          stripFocusParam()
          return
        }
        if (cancelled) return
        // Any other failure keeps the link in the address, handled: only Retry (or a reload) reads it again,
        // never the next change of the list (as `useCalendarFocus`).
        run.settle()
        toast.error(intl.formatMessage({ id: "calendar.focus.load_failed", defaultMessage: "Couldn't open that post" }), {
          duration: 10_000,
          // Closed with no Retry: the link goes, so a second click on the same alert is a new one. Off the
          // address as it is by then, not as this run read it.
          onAutoClose: () => stripAddressFocus(id),
          onDismiss: () => stripAddressFocus(id),
          action: {
            label: intl.formatMessage({ id: "calendar.load_error.retry", defaultMessage: "Retry" }),
            onClick: () => {
              focusHandledRef.current = null
              setAttempt((n) => n + 1)
            },
          },
        })
        return
      }
      resolvedFocusRef.current = { id, post: target }
      if (cancelled) return

      const action = resolveFocusAction({
        post: target,
        loadedPostIds: posts.map((p) => p.id),
        // The tab in the posts' own statuses (Drafts: draft; Scheduled and Failed: scheduled).
        statusParam: listQueryOf(statusParam).status,
        filterConnectionId,
      })

      if (action.kind === "account-data") {
        if (action.href) window.location.replace(action.href)
        else {
          toast(intl.formatMessage({ id: "drafts.focus.replies_elsewhere", defaultMessage: "Replies are shown on your channel's data page" }))
          stripFocusParam()
        }
        return
      }
      if (action.kind === "switch-status") {
        focusHandledRef.current = null
        window.history.replaceState(null, "", postsListUrl({ status: listTabOf(action.status), focus: id }))
        return
      }
      if (action.kind === "clear-account-filter") {
        focusHandledRef.current = null
        handleSelectFilterConnection(null)
        toast(intl.formatMessage({ id: "drafts.focus.all_accounts", defaultMessage: "Showing all channels" }))
        return
      }
      // Right tab, nothing filtering it out — it simply sits past this page.
      // Its rows come with it: without them the card has no delivery context at
      // all, which reads as "nothing queued" and re-opens "Post to @x" on a
      // post that still has a pending delivery.
      setPosts((prev) => (prev.some((p) => p.id === id) ? prev : [target, ...prev]))
      await refreshRowsForPosts([id])
      if (cancelled) return
      pulsePost(id)
      stripFocusParam()
    })().finally(run.settle)

    return () => { cancelled = true; run.release() }
  }, [
    focusParam,
    isLoading,
    isRefetching,
    loadError,
    posts,
    statusParam,
    filterConnectionId,
    pulsePost,
    stripFocusParam,
    handleSelectFilterConnection,
    refreshRowsForPosts,
    isListLoadInFlight,
    listLoads,
    setPosts,
    intl,
    attempt,
  ])

  // Open the Create Post modal when arriving with ?new=1 (profile audit fix deep-links).
  useEffect(() => {
    if (searchParams.get("new") === "1") {
      const draft = searchParams.get("draft") || ""
      setInitialPostContent(draft || undefined)
      setIsAddOpen(true)
      // Clean the URL so a refresh doesn't reopen the modal.
      const sp = new URLSearchParams(searchParams.toString())
      sp.delete("new")
      sp.delete("draft")
      window.history.replaceState(null, "", postsListUrl(sp))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Email deep-link: create an independent draft from a real source post and
  // open it immediately in the editor. The backend persists the source lineage.
  useEffect(() => {
    if (!repurposeParam || repurposeHandledRef.current === repurposeParam) return
    repurposeHandledRef.current = repurposeParam

    duplicatePost(repurposeParam)
      .then((copy) => {
        setRepurposedPost(copy)
        setIsAddOpen(true)
        const sp = new URLSearchParams(searchParams.toString())
        sp.delete("repurpose")
        window.history.replaceState(null, "", postsListUrl(sp))
        toast.success(intl.formatMessage({ id: "drafts.repurpose.created", defaultMessage: "Repurpose draft created from your post." }))
      })
      .catch((error) => {
        repurposeHandledRef.current = null
        toast.error(intl.formatMessage({ id: "drafts.repurpose.failed", defaultMessage: "Couldn’t open that post for repurposing." }))
        console.error("Failed to create repurpose draft", error)
      })
  }, [repurposeParam, searchParams, intl])

  return { focusedPostId, isAddOpen, setIsAddOpen, initialPostContent, setInitialPostContent,
    repurposedPost, setRepurposedPost };
}
