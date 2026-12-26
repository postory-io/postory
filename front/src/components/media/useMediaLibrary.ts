"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type { IntlShape } from "react-intl"

import {
  listMediaLibrary,
  NO_FILTERS,
  type MediaAsset,
  type MediaFilters,
  type MediaLibraryUsage,
  type MediaSort,
} from "@/services/mediaLibrary"

export const LIBRARY_PAGE_SIZE = 30
const SEARCH_DEBOUNCE_MS = 300

export interface MediaLibraryState {
  items: MediaAsset[]
  total: number
  usage: MediaLibraryUsage | null
  folderId: string | null
  openFolder: (folderId: string | null) => void
  query: string
  setQuery: (q: string) => void
  searching: boolean
  loading: boolean
  error: unknown
  hasMore: boolean
  loadMore: () => void
  reload: () => void
  refreshVisible: () => void
  /** Ask again for what failed (`error`): the chosen view's files, or the page Show more asked for. */
  retry: () => void
  /** Drop files from the list after they were deleted. */
  removeLocal: (assets: MediaAsset[]) => void
  /** Put a changed file (its alt text) in place; the posts it is in stay (only the list says them). */
  replaceLocal: (asset: MediaAsset) => void
}

/**
 * The library's ordered list, with debounced file-name search, the view's
 * filters and sort, and paging. Ignore responses after navigation, a new
 * search, filter or sort, or an ordering change.
 */
export function useMediaLibrary(
  active: boolean, view: { filters: MediaFilters; sort: MediaSort } = { filters: NO_FILTERS, sort: "newest" },
): MediaLibraryState {
  // One identity per distinct view, so a re-render with equal filters does not refetch.
  const viewKey = JSON.stringify([view.filters, view.sort])
  const [items, setItems] = useState<MediaAsset[]>([])
  const [total, setTotal] = useState(0)
  const [usage, setUsage] = useState<MediaLibraryUsage | null>(null)
  const [folderId, setFolderId] = useState<string | null>(null)
  const [query, setQuery] = useState("")
  const [search, setSearch] = useState("")
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<unknown>(null)
  /** What `error` failed to load: a further page of the files on screen, else the chosen view's first. */
  const [moreFailed, setMoreFailed] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)
  const request = useRef(0)
  const visibleCount = useRef(0)
  const reloadCount = useRef(LIBRARY_PAGE_SIZE)

  useEffect(() => {
    const next = query.trim()
    if (next === search) return
    const timer = setTimeout(() => {
      request.current += 1
      visibleCount.current = 0
      reloadCount.current = LIBRARY_PAGE_SIZE
      setLoading(true)
      setSearch(next)
    }, SEARCH_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [query, search])

  const fetchPage = useCallback(async (offset: number, count = LIBRARY_PAGE_SIZE) => {
    const [filters, sort] = JSON.parse(viewKey) as [MediaFilters, MediaSort]
    const id = ++request.current
    setLoading(true)
    setError(null)
    try {
      let page = await listMediaLibrary({ q: search, folderId, filters, sort, limit: Math.min(count, LIBRARY_PAGE_SIZE), offset })
      if (id !== request.current) return
      const fetched = [...page.items]
      while (fetched.length < count && offset + fetched.length < page.total && page.items.length > 0) {
        page = await listMediaLibrary({
          q: search, folderId, filters, sort,
          limit: Math.min(count - fetched.length, LIBRARY_PAGE_SIZE),
          offset: offset + fetched.length,
        })
        if (id !== request.current) return
        fetched.push(...page.items)
      }
      visibleCount.current = offset + fetched.length
      setItems((prev) => (offset === 0 ? fetched : [...prev, ...fetched]))
      setTotal(page.total)
      setUsage(page.usage)
    } catch (err) {
      if (id !== request.current) return
      console.error("Media library failed to load", err)
      setError(err)
      setMoreFailed(offset > 0)
    } finally {
      if (id === request.current) setLoading(false)
    }
  }, [folderId, search, viewKey])

  const openFolder = useCallback((next: string | null) => {
    if (next === folderId) return
    // A previous folder's pending response must never replace this folder's files.
    request.current += 1
    visibleCount.current = 0
    reloadCount.current = LIBRARY_PAGE_SIZE
    setLoading(true)
    setError(null)
    setItems([])
    setTotal(0)
    setQuery("")
    setSearch("")
    setFolderId(next)
  }, [folderId])

  // A new filter or sort starts from the first page.
  const fetchedView = useRef(viewKey)
  useEffect(() => {
    if (fetchedView.current === viewKey) return
    fetchedView.current = viewKey
    visibleCount.current = 0
    reloadCount.current = LIBRARY_PAGE_SIZE
  }, [viewKey])

  useEffect(() => {
    if (!active) return
    // Fetch while open and invalidate in-flight requests if this view changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void fetchPage(0, reloadCount.current)
    return () => { request.current += 1 }
  }, [active, fetchPage, reloadKey])

  const scheduleReload = useCallback((keepVisible: boolean) => {
    request.current += 1
    reloadCount.current = keepVisible ? Math.max(LIBRARY_PAGE_SIZE, visibleCount.current) : LIBRARY_PAGE_SIZE
    setLoading(true)
    setReloadKey((key) => key + 1)
  }, [])
  const reload = useCallback(() => scheduleReload(false), [scheduleReload])
  const refreshVisible = useCallback(() => scheduleReload(true), [scheduleReload])
  const retry = useCallback(() => {
    request.current += 1
    // From the first page on: the list may have changed since. A first page asks again for as many as it did.
    if (moreFailed) reloadCount.current = visibleCount.current + LIBRARY_PAGE_SIZE
    setLoading(true)
    setReloadKey((key) => key + 1)
  }, [moreFailed])

  const removeLocal = useCallback((assets: MediaAsset[]) => {
    if (!assets.length) return
    const ids = new Set(assets.map((asset) => asset.id))
    const freed = assets.reduce((n, asset) => n + asset.file_size, 0)
    setItems((prev) => prev.filter((item) => !ids.has(item.id)))
    setTotal((n) => Math.max(0, n - ids.size))
    setUsage((u) => {
      if (!u) return u
      const bytes = Math.max(0, u.bytes - freed)
      // Over the limit only while more is stored than allowed: freeing room ends it.
      return { ...u, files: Math.max(0, u.files - ids.size), bytes, over_limit: u.over_limit && u.max_bytes !== null && bytes > u.max_bytes }
    })
  }, [])

  const replaceLocal = useCallback((asset: MediaAsset) => {
    setItems((prev) => prev.map((item) => (item.id === asset.id ? { ...item, ...asset, posts: item.posts } : item)))
  }, [])

  return {
    items,
    total,
    usage,
    folderId,
    openFolder,
    query,
    setQuery,
    searching: Boolean(query.trim() || search),
    loading,
    error,
    // A view whose first page failed still shows the last one's files: nothing to add to them.
    hasMore: items.length < total && (!error || moreFailed),
    loadMore: () => void fetchPage(items.length),
    reload,
    refreshVisible,
    retry,
    removeLocal,
    replaceLocal,
  }
}

const BYTE_UNITS = ["b", "kb", "mb", "gb"] as const

/**
 * "1.2 GB", "340 MB", "12 KB" in en, "1,2 GB", "340 MB" in de — binary units,
 * one decimal under 10, the unit and the number in the app's language.
 */
/**
 * A shortage in the file's own unit and precision, so the numbers add up:
 * the file rounded up, the free room down, and what is missing their
 * difference ("File size 150 MB. Available 59 MB. You need 91 MB more.").
 */
export function formatShortage(intl: IntlShape, fileBytes: number, availableBytes: number) {
  let scale = 1
  let unit = 0
  while (fileBytes / scale >= 1024 && unit < BYTE_UNITS.length - 1) {
    scale *= 1024
    unit += 1
  }
  const step = fileBytes / scale < 10 && unit > 0 ? 0.1 : 1
  const size = Math.ceil(fileBytes / scale / step - 1e-9)
  const available = Math.min(size, Math.floor(Math.max(0, availableBytes) / scale / step + 1e-9))
  const shown = (count: number) => intl.formatMessage(
    { id: "media_library.size", defaultMessage: "{value} {unit, select, b {B} kb {KB} mb {MB} other {GB}}" },
    { value: intl.formatNumber(count * step, { useGrouping: false, maximumFractionDigits: 1 }), unit: BYTE_UNITS[unit] },
  )
  return { size: shown(size), available: shown(available), missing: shown(Math.max(size - available, 1)) }
}

export function formatBytes(intl: IntlShape, bytes: number): string {
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < BYTE_UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  const rounded = value < 10 && unit > 0 ? Math.round(value * 10) / 10 : Math.round(value)
  return intl.formatMessage(
    { id: "media_library.size", defaultMessage: "{value} {unit, select, b {B} kb {KB} mb {MB} other {GB}}" },
    { value: intl.formatNumber(rounded, { useGrouping: false }), unit: BYTE_UNITS[unit] },
  )
}
