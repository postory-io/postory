"use client"

import { useState, useEffect, useRef, useCallback } from "react"
import { Loader2, Search, X } from "lucide-react"
import { useIntl } from "react-intl"
import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"

const DEBOUNCE_MS = 600
const MIN_CHARS = 2

interface PostsSearchInputProps {
  /** Current debounced query (read from URL). */
  value: string
  /** Fires with debounced query (or "" when cleared). Only fires when committing to URL. */
  onChange: (q: string) => void
  /** Called when the user clears via X or Esc, or clicks outside while empty. */
  onClose?: () => void
  /** When true, the kbd hint is replaced with a small spinner. */
  isLoading?: boolean
  /** Whether to focus the input on mount. Defaults to true. */
  autoFocus?: boolean
  placeholder?: string
  /** Tailwind width override. Defaults to "w-full sm:w-72" (inline desktop usage). */
  widthClassName?: string
}

/**
 * Pure search input — owns local query state, debounce, focus tracking,
 * Esc-to-clear, and outside-click-to-close (with `onClose`). `<PostsSearchBar>`
 * is the list's row field over it.
 */
export function PostsSearchInput({
  value,
  onChange,
  onClose,
  isLoading = false,
  autoFocus = true,
  placeholder,
  widthClassName = "w-full sm:w-72",
}: PostsSearchInputProps) {
  const intl = useIntl()
  const [query, setQuery] = useState(value)
  const [prevValue, setPrevValue] = useState(value)
  const [isFocused, setIsFocused] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)

  // Sync from URL only when the input ISN'T focused. If the user is actively
  // typing, never overwrite their local state — otherwise the URL echo from
  // our own debounced onChange (or any other parent re-render mid-typing)
  // clobbers in-flight characters and yanks focus.
  if (value !== prevValue) {
    setPrevValue(value)
    if (!isFocused) setQuery(value)
  }

  // Debounce -> onChange. Min-2-chars OR fully empty (to clear).
  useEffect(() => {
    const trimmed = query.trim()
    if (trimmed === value) return
    if (trimmed.length > 0 && trimmed.length < MIN_CHARS) return
    const t = window.setTimeout(() => onChange(trimmed), DEBOUNCE_MS)
    return () => window.clearTimeout(t)
  }, [query, value, onChange])

  // Outside-click closes when the input is empty (no in-progress query to lose).
  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (!containerRef.current?.contains(e.target as Node) && !query.trim()) {
        onClose?.()
      }
    }
    document.addEventListener("mousedown", handleClick)
    return () => document.removeEventListener("mousedown", handleClick)
  }, [query, onClose])

  const clearAndClose = useCallback(() => {
    setQuery("")
    if (value) onChange("") // commit clear if URL had a query
    onClose?.()
  }, [onChange, onClose, value])

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLInputElement>) => {
      if (e.key === "Escape") {
        e.preventDefault()
        clearAndClose()
      }
    },
    [clearAndClose]
  )

  return (
    <div ref={containerRef} className={`relative ${widthClassName}`}>
      <Search className="absolute left-3 top-1/2 -translate-y-1/2 size-4 text-muted-foreground pointer-events-none" />
      <Input
        ref={inputRef}
        type="text"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onFocus={() => setIsFocused(true)}
        onBlur={() => setIsFocused(false)}
        onKeyDown={handleKeyDown}
        aria-label={intl.formatMessage({ id: "posts.search.open", defaultMessage: "Search posts" })}
        placeholder={placeholder ?? intl.formatMessage({ id: "posts.search.placeholder", defaultMessage: "Search posts..." })}
        autoFocus={autoFocus}
        className={cn("h-9 rounded-lg border-line2 pl-9", query ? "pr-14 sm:pointer-fine:pr-20" : "pr-9 sm:pointer-fine:pr-20")}
      />
      <div className="absolute right-2 top-1/2 -translate-y-1/2 flex items-center gap-1">
        {query && (
          <button
            type="button"
            onClick={clearAndClose}
            className="tap-target p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors pointer-coarse:p-2"
            aria-label={intl.formatMessage({ id: "posts.search.clear", defaultMessage: "Clear search" })}
          >
            <X className="size-3.5" />
          </button>
        )}
        {isLoading ? (
          <Loader2 className="size-4 animate-spin text-muted-foreground" />
        ) : (
          <kbd className="hidden sm:pointer-fine:inline-flex items-center gap-0.5 rounded-md border border-border bg-muted px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
            <span className="text-xs">⌘</span>K
          </kbd>
        )}
      </div>
    </div>
  )
}

interface PostsSearchBarProps {
  value: string
  onChange: (q: string) => void
  isLoading?: boolean
  placeholder?: string
  /** The field's width (the Calendar page row's: `w-64`, narrowed while it is tight). */
  widthClassName?: string
}

/**
 * The list's search, an always-visible field in the Calendar page row's look
 * (one place in every width; was: an icon that opened the field,
 * and on a phone a toggle with the field on a row below). Cmd/Ctrl+K focuses it.
 */
export function PostsSearchBar({ value, onChange, isLoading = false, placeholder, widthClassName = "w-64" }: PostsSearchBarProps) {
  const boxRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    function handleKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault()
        boxRef.current?.querySelector("input")?.focus()
      }
    }
    document.addEventListener("keydown", handleKey)
    return () => document.removeEventListener("keydown", handleKey)
  }, [])

  return (
    <div ref={boxRef} data-testid="posts-search" className={widthClassName}>
      <PostsSearchInput
        value={value}
        onChange={onChange}
        isLoading={isLoading}
        placeholder={placeholder}
        autoFocus={false}
        widthClassName="w-full"
      />
    </div>
  )
}
