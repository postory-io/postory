"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { duplicatePost, getPost } from "@/services/posts";
import { ApiError } from "@/services/api";
import { focusRunGuard, resolveFocusAction } from "@/components/post/postFocusResolution";
import { postsListUrl } from "@/lib/postsListUrl";
import type { Post } from "@/types/post";
import { listQueryOf, listTabOf, type DraftFilters } from "./useDraftFilters";
import type { DraftsFeed } from "./useDraftsFeed";

/** URL entry points reuse the existing focus policy and async run guard. */
export function useDraftDeepLinks(filters: DraftFilters, feed: DraftsFeed) {
  const intl = useIntl();
  const { searchParams, statusParam, focusParam, repurposeParam, filterConnectionId, handleSelectFilterConnection } = filters;
  const { posts, setPosts, isLoading, isRefetching, loadError, refreshRowsForPosts, isListLoadInFlight, listLoads } = feed;
  const [focusedPostId, setFocusedPostId] = useState<string | null>(null)
  const focusHandledRef = useRef<string | null>(null)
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

  const pulsePost = useCallback((id: string) => {
    setFocusedPostId(id)
    if (focusTimerRef.current) window.clearTimeout(focusTimerRef.current)
    focusTimerRef.current = window.setTimeout(() => setFocusedPostId(null), 3000)
    requestAnimationFrame(() => {
      document.getElementById(`post-${id}`)?.scrollIntoView({ behavior: "smooth", block: "center" })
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
        }
        stripFocusParam()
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
