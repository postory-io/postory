"use client"

import { useCallback, useEffect, useId, useRef, useState, type RefObject } from "react"
import { createPortal } from "react-dom"
import { useIntl } from "react-intl"
import { AccountAvatar } from "@/components/ui/account-avatar"
import { VerifiedBadge } from "@/components/ui/verified-badge"
import { cn } from "@/lib/utils"
import { searchMentions, type MentionCandidate } from "@/services/mentions"
import { caretListSide, caretOffset, insertMention, mentionQueryAt, typeInto, type MentionQuery } from "./mentionText"

export interface MentionAutocompleteProps {
  /** The textarea to watch. Its owner keeps the value: an insert is typed
   *  into it, so the owner's `onChange` runs as if the user typed. */
  textareaRef: RefObject<HTMLTextAreaElement | null>
  /** The account the post is for; none (or a network without mention
   *  search, e.g. Threads) shows nothing. */
  connectionId: string | null | undefined
  disabled?: boolean
}

/** Wait after the last keystroke before asking the server. */
export const MENTION_DEBOUNCE_MS = 350
/** A further pause on a whole X handle before its exact check: that lookup is
 *  paid, so it never runs for a prefix the user is still typing through. */
export const EXACT_LOOKUP_PAUSE_MS = 700
/** A whole X handle worth a paid check: 4-15 letters, digits or underscores
 *  (shorter ones are mostly prefixes of the handle being typed). */
const X_EXACT_HANDLE = /^[A-Za-z0-9_]{4,15}$/

interface Answer {
  platform: string
  results: MentionCandidate[]
}

/** Ask for the exact check only on X, for a whole handle no free answer
 *  already starts with (the user is likely typing toward it), and never for
 *  a prefix of a handle already checked: `checked` holds this session's. */
export function wantsExactLookup(answer: Answer, query: string, checked: ReadonlySet<string>): boolean {
  if (answer.platform !== "x" || !X_EXACT_HANDLE.test(query)) return false
  const q = query.toLowerCase()
  if (answer.results.some((c) => c.handle.toLowerCase().startsWith(q))) return false
  for (const handle of checked) if (handle.startsWith(q)) return false
  return true
}
/** One empty list, so an unanswered query keeps the key handler's dependencies stable. */
const NO_RESULTS: MentionCandidate[] = []
const POPOVER_WIDTH = 288
const POPOVER_HEIGHT = 256

interface Placement {
  container: HTMLElement
  top: number
  left: number
  above: boolean
  maxHeight: number
}

function placeAt(el: HTMLTextAreaElement, at: MentionQuery): Placement {
  const caret = caretOffset(el, at.start)
  const box = el.getBoundingClientRect()
  const caretTop = box.top + caret.top
  const caretBottom = caretTop + caret.height
  // Inside a dialog the list must stay in its DOM: an outside click would close it.
  const dialog = el.closest<HTMLElement>('[role="dialog"]')
  const container = dialog ?? document.body
  const frame = dialog
    ? dialog.getBoundingClientRect()
    : { top: -window.scrollY, left: -window.scrollX, width: document.documentElement.clientWidth }
  const scrollTop = dialog ? dialog.scrollTop : 0
  const { above, maxHeight } = caretListSide(caretTop, caretBottom, POPOVER_HEIGHT)
  const left = Math.max(8, Math.min(box.left + caret.left - frame.left, frame.width - POPOVER_WIDTH - 8))
  const top = (above ? caretTop - 4 : caretBottom + 4) - frame.top + scrollTop
  return { container, top, left, above, maxHeight }
}

/** `@` + a handle's first characters in the textarea opens a list of
 *  accounts to mention (keyboard: arrows, Enter or Tab, Escape); picking one
 *  writes `@handle ` in place of what was typed. */
export function MentionAutocomplete({ textareaRef, connectionId, disabled = false }: MentionAutocompleteProps) {
  const intl = useIntl()
  const listId = useId()
  const [match, setMatch] = useState<MentionQuery | null>(null)
  // An answer belongs to the account and query it was asked for: another's is never offered.
  const [answered, setAnswered] = useState<{ key: string; results: MentionCandidate[] } | null>(null)
  const [loading, setLoading] = useState(false)
  const [active, setActive] = useState(0)
  const [placement, setPlacement] = useState<Placement | null>(null)
  const cache = useRef(new Map<string, Answer>())
  // Handles (lowercase, per account) whose paid exact check already ran.
  const exactChecked = useRef(new Map<string, Set<string>>())
  // The `@query` the user closed with Escape: it stays closed until it changes.
  const dismissed = useRef<string | null>(null)
  // Accounts whose network answered it has no mention search (Threads).
  const [unavailable, setUnavailable] = useState<readonly string[]>([])

  const enabled = !disabled && !!connectionId && !unavailable.includes(connectionId)
  const open = enabled && match !== null && placement !== null
  const currentKey = match && connectionId ? `${connectionId}:${match.query.toLowerCase()}` : null
  const results = answered && answered.key === currentKey ? answered.results : NO_RESULTS
  const pending = loading || answered?.key !== currentKey
  const close = useCallback(() => {
    setMatch(null)
    setPlacement(null)
  }, [])

  // Follows the caret: typing, clicks and arrow keys in the textarea.
  const read = useCallback(() => {
    const el = textareaRef.current
    if (!el || !enabled || el.selectionStart !== el.selectionEnd) return close()
    const next = mentionQueryAt(el.value, el.selectionStart)
    if (!next || dismissed.current === `${next.start}:${next.query}`) return close()
    dismissed.current = null
    setMatch((prev) => (prev && prev.start === next.start && prev.query === next.query ? prev : next))
    setPlacement(placeAt(el, next))
  }, [textareaRef, enabled, close])

  // Ask the server once typing pauses; a newer query aborts the older one. On
  // X a longer pause on a whole handle then asks for its exact check.
  useEffect(() => {
    if (!open || !match || !connectionId) return
    const query = match.query
    const key = `${connectionId}:${query.toLowerCase()}`
    const abort = new AbortController()
    let timer: number | undefined
    const pause = (ms: number) => new Promise<void>((resolve) => {
      timer = window.setTimeout(resolve, ms)
    })
    const show = (answer: Answer) => {
      setAnswered({ key, results: answer.results })
      setActive(0)
    }
    const ask = async (exact: boolean): Promise<Answer | null> => {
      const cacheKey = exact ? `${key}:exact` : key
      const hit = cache.current.get(cacheKey)
      if (hit) return hit
      await pause(exact ? EXACT_LOOKUP_PAUSE_MS : MENTION_DEBOUNCE_MS)
      if (abort.signal.aborted) return null
      if (exact) {
        // Counted once it is sent: a check the user typed past never ran.
        const checked = exactChecked.current.get(connectionId) ?? new Set<string>()
        exactChecked.current.set(connectionId, checked.add(query.toLowerCase()))
      }
      const found = await searchMentions(connectionId, query, abort.signal, exact)
      if (found.state !== "available") {
        setUnavailable((ids) => [...ids, connectionId])
        close()
        return null
      }
      const answer = { platform: found.platform, results: found.results }
      cache.current.set(cacheKey, answer)
      return answer
    }
    const run = async () => {
      if (!cache.current.has(key)) setLoading(true)
      const first = await ask(false)
      if (!first || abort.signal.aborted) return
      show(first)
      setLoading(false)
      if (!wantsExactLookup(first, query, exactChecked.current.get(connectionId) ?? new Set())) return
      const exact = await ask(true)
      if (exact && !abort.signal.aborted) show(exact)
    }
    run().catch((error: unknown) => {
      if (abort.signal.aborted) return
      setAnswered({ key, results: [] })
      setLoading(false)
      // A failed search costs only the suggestions; the post is untouched.
      console.warn("mention search failed", error)
    })
    return () => {
      window.clearTimeout(timer)
      abort.abort()
    }
  }, [open, match, connectionId, close])

  const pick = useCallback(
    (candidate: MentionCandidate) => {
      const el = textareaRef.current
      if (!el || !match) return
      const next = insertMention(el.value, match, candidate.handle)
      close()
      typeInto(el, next.value, next.caret)
    },
    [textareaRef, match, close],
  )

  // Window, capture phase: ahead of a dialog's own Escape handler and React's.
  useEffect(() => {
    const isOurs = (e: Event) => e.target !== null && e.target === textareaRef.current
    const onInputOrMove = (e: Event) => {
      if (isOurs(e)) read()
    }
    const onBlur = (e: Event) => {
      if (isOurs(e)) close()
    }
    const onKey = (e: KeyboardEvent) => {
      if (!isOurs(e) || !open) return
      const count = results.length
      if (e.key === "Escape") {
        if (match) dismissed.current = `${match.start}:${match.query}`
        close()
      }
      else if (e.key === "ArrowDown" && count) setActive((i) => (i + 1) % count)
      else if (e.key === "ArrowUp" && count) setActive((i) => (i - 1 + count) % count)
      else if ((e.key === "Enter" || e.key === "Tab") && count && !e.shiftKey && !e.isComposing)
        pick(results[Math.min(active, count - 1)])
      else return
      e.preventDefault()
      e.stopPropagation()
    }
    window.addEventListener("input", onInputOrMove)
    window.addEventListener("click", onInputOrMove)
    window.addEventListener("keyup", onInputOrMove)
    window.addEventListener("focusout", onBlur, true)
    window.addEventListener("keydown", onKey, true)
    return () => {
      window.removeEventListener("input", onInputOrMove)
      window.removeEventListener("click", onInputOrMove)
      window.removeEventListener("keyup", onInputOrMove)
      window.removeEventListener("focusout", onBlur, true)
      window.removeEventListener("keydown", onKey, true)
    }
  }, [textareaRef, read, close, pick, open, results, active, match])

  // The list is placed in the dialog's coordinates once; a scroll inside it
  // (the composer's own pane), the page or a resize moves the caret, so the
  // list is placed again — the list's own scroll aside.
  useEffect(() => {
    const el = textareaRef.current
    if (!open || !match || !el) return
    let frame = 0
    const replace = (e: Event) => {
      const list = document.getElementById(listId)
      if (list && e.target instanceof Node && list.contains(e.target)) return
      window.cancelAnimationFrame(frame)
      frame = window.requestAnimationFrame(() => setPlacement(placeAt(el, match)))
    }
    window.addEventListener("scroll", replace, true)
    window.addEventListener("resize", replace)
    return () => {
      window.cancelAnimationFrame(frame)
      window.removeEventListener("scroll", replace, true)
      window.removeEventListener("resize", replace)
    }
  }, [textareaRef, open, match, listId])

  // The textarea names the list it drives (combobox pattern).
  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.setAttribute("aria-autocomplete", "list")
    el.setAttribute("aria-expanded", open ? "true" : "false")
    if (open) el.setAttribute("aria-controls", listId)
    else el.removeAttribute("aria-controls")
    if (open && results.length) el.setAttribute("aria-activedescendant", `${listId}-${active}`)
    else el.removeAttribute("aria-activedescendant")
  }, [textareaRef, open, listId, results.length, active])

  if (!open || !placement) return null
  const empty = !pending && results.length === 0

  return createPortal(
    <div
      id={listId}
      role="listbox"
      aria-label={intl.formatMessage({ id: "mentions.list_label", defaultMessage: "Accounts to mention" })}
      style={{ top: placement.top, left: placement.left, width: POPOVER_WIDTH, maxHeight: placement.maxHeight }}
      className={cn(
        "absolute z-50 overflow-y-auto rounded-md border bg-popover p-1 text-popover-foreground shadow-md",
        placement.above && "-translate-y-full",
      )}
      // Keep the textarea focused: a click picks without blurring it.
      onMouseDown={(e) => e.preventDefault()}
    >
      {results.map((candidate, index) => (
        <div
          key={candidate.handle}
          id={`${listId}-${index}`}
          role="option"
          aria-selected={index === active}
          onMouseEnter={() => setActive(index)}
          onClick={() => pick(candidate)}
          className={cn(
            "flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm",
            index === active && "bg-accent text-accent-foreground",
          )}
        >
          <AccountAvatar
            avatarUrl={candidate.avatar_url}
            username={candidate.handle}
            displayName={candidate.display_name}
            size={24}
          />
          <span className="min-w-0 flex-1">
            {candidate.display_name && (
              <span className="flex items-center gap-1 truncate font-medium">
                <span className="truncate">{candidate.display_name}</span>
                {candidate.verified && <VerifiedBadge type="blue" />}
              </span>
            )}
            <span className="ltr-run block truncate text-muted-foreground">@{candidate.handle}</span>
          </span>
        </div>
      ))}
      {pending && results.length === 0 && (
        <p className="px-2 py-1.5 text-sm text-muted-foreground">
          {intl.formatMessage({ id: "mentions.searching", defaultMessage: "Searching…" })}
        </p>
      )}
      {empty && (
        <p className="px-2 py-1.5 text-sm text-muted-foreground">
          {intl.formatMessage({ id: "mentions.no_results", defaultMessage: "No accounts found" })}
        </p>
      )}
    </div>,
    placement.container,
  )
}
