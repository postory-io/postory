"use client";

import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { postsListUrl, type PostsListStatus } from "@/lib/postsListUrl";
import { parseStatusFilter, type CalendarStatusFilter } from "@/components/calendar/statusFilter";
import type { PostStatus } from "@/types/post";
import type { ConnectorResponse } from "@/types/connector";

/** What a tab asks `GET /api/posts` for: its `status`, and for Scheduled and
 *  Failed the kind of delivery (`delivery`, `services/posts/delivery_tabs.py`). */
export function listQueryOf(tab: PostsListStatus): { status: PostStatus | "published" | "all"; delivery?: "waiting" | "failed" } {
  if (tab === "drafts") return { status: "draft" };
  if (tab === "scheduled") return { status: "scheduled", delivery: "waiting" };
  if (tab === "failed") return { status: "scheduled", delivery: "failed" };
  return { status: tab };
}

/** The tab a post's own status lists it under (a focus deep link's switch). */
export function listTabOf(status: PostStatus | "published"): PostsListStatus {
  return status === "draft" ? "drafts" : status;
}

/** The account filter the list shares with the calendar (`useCalendarPageState` owns it),
 *  and the status both modes share (the tab is the calendar's status filter). */
export interface PostsListAccountFilter {
  connectors: ConnectorResponse[];
  filterConnectionId: string | null;
  onSelectConnection: (id: string | null) => void;
  labelIds: string[];
  setLabelIds: (ids: string[]) => void;
  /** `?status=`, else the status last picked in either mode (`useCalendarPageState`). */
  statusFilter: CalendarStatusFilter;
  /** Remember a tab pick for both modes (the Archive is not kept); the list writes its own address. */
  rememberStatusFilter: (s: CalendarStatusFilter) => void;
}

export function useDraftFilters({ connectors, filterConnectionId, onSelectConnection, labelIds, setLabelIds,
  statusFilter, rememberStatusFilter }: PostsListAccountFilter) {
  const searchParams = useSearchParams()
  // `?view=history` (the calendar's retired History) is the Published tab;
  // `useCalendarPageState` rewrites that URL on entry.
  const rawStatusParam = searchParams.get("view") === "history" ? "published" : searchParams.get("status")
  // A list address with no status opens the status last picked in either mode,
  // else All; a link's own ?status= always
  // wins, an old one (`draft`) in the shared vocabulary, an unknown one All.
  const statusParam: PostsListStatus = parseStatusFilter(rawStatusParam) ?? (rawStatusParam ? "all" : statusFilter)
  const queryParam = searchParams.get("q") || ""
  const focusParam = searchParams.get("focus")
  const repurposeParam = searchParams.get("repurpose")
  // Date filter is local state (not URL) — same as the account filter. Driving it
  // through the URL would trigger a full Next.js RSC navigation on every change,
  // which blocks the main thread (~500ms) and freezes the filter popover.
  const [dateFrom, setDateFrom] = useState<string | null>(null)
  const [dateTo, setDateTo] = useState<string | null>(null)

  const isScheduled = statusParam === "scheduled";
  const isPublished = statusParam === "published";
  // An old link's status (`draft`) is rewritten in the shared vocabulary, a
  // malformed one to All (no status), never sent to the API. Keep every
  // unrelated deep-link parameter (focus, q, repurpose, etc.) intact.
  useEffect(() => {
    if (!rawStatusParam || rawStatusParam === statusParam) return
    const sp = new URLSearchParams(searchParams.toString())
    if (statusParam === "all") sp.delete("status")
    else sp.set("status", statusParam)
    window.history.replaceState(null, "", postsListUrl(sp))
  }, [rawStatusParam, searchParams, statusParam])

  // The remembered tab, opened from a status-less address, is written into it
  // (replace, every other param kept) so the address says what shows.
  useEffect(() => {
    if (rawStatusParam || statusParam === "all") return
    const sp = new URLSearchParams(searchParams.toString())
    sp.set("status", statusParam)
    window.history.replaceState(null, "", postsListUrl(sp))
  }, [rawStatusParam, searchParams, statusParam])

  const setQueryParam = useCallback((value: string) => {
    const sp = new URLSearchParams(searchParams.toString())
    if (value) sp.set("q", value); else sp.delete("q")
    window.history.replaceState(null, "", postsListUrl(sp))
  }, [searchParams])

  const setDateRange = useCallback((from: string | null, to: string | null) => {
    setDateFrom(from)
    setDateTo(to)
  }, [])

  // Clear every list filter — text, date AND the account dropdown, which
  // persists across sessions and is the one users forget is on.
  const clearAllFilters = useCallback(() => {
    setDateFrom(null)
    setDateTo(null)
    setQueryParam("")
    if (labelIds.length) setLabelIds([])
    onSelectConnection(null)
  }, [setQueryParam, onSelectConnection, labelIds, setLabelIds])

  // One toolbar on every tab: search and the date range
  // show on Scheduled and Failed too, where the range is when the delivery goes
  // (or went) out; on Published when the post went out.
  const hasActiveFilter = Boolean(queryParam || dateFrom || dateTo || filterConnectionId || labelIds.length)

  // A tab keeps the search (`?q=`) and the labels; it is remembered for both
  // modes (the Archive never: `rememberStatusFilter`).
  const handleTabChange = (value: PostsListStatus) => {
    rememberStatusFilter(value);
    window.history.pushState(null, "", postsListUrl({
      status: value === "all" ? null : value,
      q: queryParam,
      labels: labelIds.join(","),
    }));
  };
  return { searchParams, statusParam, queryParam, focusParam, repurposeParam,
    dateFrom, dateTo, filterConnectionId, labelIds, connectors, handleSelectFilterConnection: onSelectConnection,
    setQueryParam, setDateRange, clearAllFilters, hasActiveFilter, isScheduled, isPublished,
    handleTabChange };
}

export type DraftFilters = ReturnType<typeof useDraftFilters>;
