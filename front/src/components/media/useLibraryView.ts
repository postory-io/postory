"use client"

import { useCallback, useEffect, useState } from "react"

import { useAuth } from "@/hooks/useAuth"
import { NO_FILTERS, type MediaFilters, type MediaSort } from "@/services/mediaLibrary"

/**
 * The page and the composer/chat picker each remember their own view; the reference-video
 * picker too, and it always opens on videos (a reference takes no photo); the
 * reference-audio picker on audio.
 */
export type LibrarySurface = "page" | "picker" | "videos" | "audio"

/** The type a surface always shows, if any. */
const FIXED_TYPE: Partial<Record<LibrarySurface, MediaFilters["type"]>> = { videos: "video", audio: "audio" }

export const SORTS: MediaSort[] = ["newest", "oldest", "recently_used", "largest", "name"]

export interface LibraryView {
  filters: MediaFilters
  sort: MediaSort
  setFilters: (next: MediaFilters) => void
  setSort: (next: MediaSort) => void
  clearFilters: () => void
  /** Any filter on. */
  filtered: boolean
  /** How many filter values are on (the Filters button's count). */
  activeCount: number
}

const storageKey = (surface: LibrarySurface, userId: string) => `postory-media-view:${surface}:${userId}`

function stored(raw: string | null): { filters: MediaFilters; sort: MediaSort } | null {
  if (!raw) return null
  try {
    const value = JSON.parse(raw) as { filters?: Partial<MediaFilters>; sort?: string }
    const list = <T,>(items: unknown): T[] => (Array.isArray(items) ? items.filter((item) => typeof item === "string") as T[] : [])
    const type = value.filters?.type
    return {
      filters: {
        type: type === "image" || type === "video" || type === "audio" ? type : null,
        usedIn: list(value.filters?.usedIn),
        accountIds: list(value.filters?.accountIds),
        sources: list(value.filters?.sources),
      },
      sort: SORTS.includes(value.sort as MediaSort) ? value.sort as MediaSort : "newest",
    }
  } catch {
    return null
  }
}

/** The gallery's filters and sort, remembered per user and surface in this browser. */
export function useLibraryView(surface: LibrarySurface): LibraryView {
  const userId = useAuth().user?.id ?? null
  const [filters, setFiltersState] = useState<MediaFilters>(FIXED_TYPE[surface] ? { ...NO_FILTERS, type: FIXED_TYPE[surface] } : NO_FILTERS)
  const [sort, setSortState] = useState<MediaSort>("newest")

  // Read after mount: localStorage during render is a hydration mismatch.
  useEffect(() => {
    if (!userId) return
    const saved = stored(window.localStorage.getItem(storageKey(surface, userId)))
    if (!saved) return
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setFiltersState(FIXED_TYPE[surface] ? { ...saved.filters, type: FIXED_TYPE[surface] } : saved.filters)
    setSortState(saved.sort)
  }, [surface, userId])

  const save = useCallback((next: { filters: MediaFilters; sort: MediaSort }) => {
    if (!userId) return
    try {
      window.localStorage.setItem(storageKey(surface, userId), JSON.stringify(next))
    } catch {
      // A full or blocked storage only loses the memory of the view.
    }
  }, [surface, userId])

  const setFilters = useCallback((next: MediaFilters) => {
    setFiltersState(next)
    save({ filters: next, sort })
  }, [save, sort])
  const setSort = useCallback((next: MediaSort) => {
    setSortState(next)
    save({ filters, sort: next })
  }, [save, filters])

  const activeCount = (filters.type ? 1 : 0) + filters.usedIn.length + filters.accountIds.length + filters.sources.length
  return {
    filters,
    sort,
    setFilters,
    setSort,
    clearFilters: useCallback(() => setFilters(NO_FILTERS), [setFilters]),
    filtered: activeCount > 0,
    activeCount,
  }
}
