"use client"

import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode, type RefObject } from "react"
import { createPortal } from "react-dom"
import { Check } from "lucide-react"

import { GLASS_POPOVER } from "@/components/chat/composer/glass"
import { caretListSide, caretOffset } from "@/components/mentions/mentionText"
import { cn } from "@/lib/utils"

import type { TextQuery } from "./textMenuQuery"

export interface TextMenuProps<T extends { id: string }> {
  /** The textarea the menu is typed in. Its owner keeps the value: a pick sets it through `onTextChange`. */
  textareaRef: RefObject<HTMLTextAreaElement | null>
  /** The query the caret is in, or null. Keep it stable. */
  queryAt: (value: string, caret: number) => TextQuery | null
  /** The items a query finds, in the order shown. Keep it stable. */
  find: (query: string) => T[]
  /** A pick: the text after it and its caret. */
  onPick: (item: T, value: string, at: TextQuery) => { value: string; caret: number }
  onTextChange: (value: string) => void
  renderItem: (item: T) => ReactNode
  /** The items already on the message. */
  chosenIds: string[]
  /** Shown when a query finds nothing; none: the menu does not open then. */
  empty?: ReactNode
  /** A heading over each run of items of one group (the `@` menu's Attached and Connectors); none: one flat list. */
  groupOf?: (item: T) => string | undefined
  label: string
  disabled?: boolean
  "data-testid": string
}

const MENU_WIDTH = 320
const MENU_HEIGHT = 288

interface Placement {
  container: HTMLElement
  top: number
  left: number
  above: boolean
  maxHeight: number
}

function placeAt(el: HTMLTextAreaElement, at: TextQuery): Placement {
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
  // The chat's composer sits at the bottom: the list opens above when there is no room under it.
  const { above, maxHeight } = caretListSide(caretTop, caretBottom, MENU_HEIGHT)
  const width = Math.min(MENU_WIDTH, frame.width - 16)
  const left = Math.max(8, Math.min(box.left + caret.left - frame.left, frame.width - width - 8))
  const top = (above ? caretTop - 4 : caretBottom + 4) - frame.top + scrollTop
  return { container, top, left, above, maxHeight }
}

/**
 * A menu typed in a textarea, at the caret (the MentionAutocomplete pattern): what the `/`
 * skills and `@` elements and connectors menus share — where it opens, the keys (arrows; Enter or Tab
 * pick; Escape closes until the query changes) and the combobox aria.
 */
export function TextMenu<T extends { id: string }>({
  textareaRef, queryAt, find, onPick, onTextChange, renderItem, chosenIds, empty, groupOf, label, disabled = false, "data-testid": testId,
}: TextMenuProps<T>) {
  const listId = useId()
  const [match, setMatch] = useState<TextQuery | null>(null)
  const [placement, setPlacement] = useState<Placement | null>(null)
  const [active, setActive] = useState(0)
  // The query closed with Escape stays closed until it changes.
  const dismissed = useRef<string | null>(null)

  const results = useMemo(() => (match ? find(match.query) : []), [find, match])
  const open = !disabled && match !== null && placement !== null && (results.length > 0 || empty !== undefined)
  const matchRef = useRef<TextQuery | null>(null)
  const close = useCallback(() => {
    matchRef.current = null
    setMatch(null)
    setPlacement(null)
  }, [])

  const read = useCallback(() => {
    const el = textareaRef.current
    if (!el || disabled || el.selectionStart !== el.selectionEnd) return close()
    const next = queryAt(el.value, el.selectionStart)
    if (!next || dismissed.current === `${next.start}:${next.query}`) return close()
    dismissed.current = null
    const prev = matchRef.current
    if (!prev || prev.start !== next.start || prev.query !== next.query) {
      matchRef.current = next
      setMatch(next)
      setActive(0)
    }
    setPlacement(placeAt(el, next))
  }, [textareaRef, disabled, close, queryAt])

  const pick = useCallback((item: T) => {
    const el = textareaRef.current
    if (!el || !match) return
    close()
    const next = onPick(item, el.value, match)
    onTextChange(next.value)
    window.requestAnimationFrame(() => {
      el.focus()
      el.setSelectionRange(next.caret, next.caret)
    })
  }, [textareaRef, match, close, onTextChange, onPick])

  // Window, capture phase: ahead of the composer's own Enter-to-send.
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
      } else if (e.key === "ArrowDown" && count) setActive((i) => (i + 1) % count)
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

  // A scroll or resize moves the caret: the list is placed again (its own scroll aside).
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

  // The textarea names the list it drives (combobox pattern). Two menus share one textarea:
  // a closing one clears only its own list.
  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.setAttribute("aria-autocomplete", "list")
    if (!el.hasAttribute("aria-expanded")) el.setAttribute("aria-expanded", "false")
    if (!open) return
    el.setAttribute("aria-expanded", "true")
    el.setAttribute("aria-controls", listId)
    return () => {
      if (el.getAttribute("aria-controls") !== listId) return
      el.setAttribute("aria-expanded", "false")
      el.removeAttribute("aria-controls")
      el.removeAttribute("aria-activedescendant")
    }
  }, [textareaRef, open, listId])
  useEffect(() => {
    const el = textareaRef.current
    if (!el || !open) return
    if (results.length) el.setAttribute("aria-activedescendant", `${listId}-${active}`)
    else el.removeAttribute("aria-activedescendant")
  }, [textareaRef, open, listId, results.length, active])

  // Keep the active option in view as the arrows move it.
  useEffect(() => {
    if (!open) return
    document.getElementById(`${listId}-${active}`)?.scrollIntoView({ block: "nearest" })
  }, [open, active, listId])

  if (!open || !placement) return null

  return createPortal(
    <div
      id={listId}
      role="listbox"
      data-testid={testId}
      aria-label={label}
      style={{ top: placement.top, left: placement.left, maxHeight: placement.maxHeight, width: `min(${MENU_WIDTH}px, calc(100vw - 16px))` }}
      className={cn(
        GLASS_POPOVER,
        "absolute z-50 overflow-y-auto overscroll-contain p-1",
        placement.above && "-translate-y-full",
      )}
      // Keep the textarea focused: a click picks without blurring it.
      onMouseDown={(e) => e.preventDefault()}
    >
      {results.map((item, index) => {
        const chosen = chosenIds.includes(item.id)
        const group = groupOf?.(item)
        const heading = group && (index === 0 || groupOf?.(results[index - 1]) !== group) ? group : null
        return (
          <div key={item.id} role="presentation">
          {heading && (
            <div role="presentation" className={cn("px-2 pb-1 text-[11px] font-medium uppercase tracking-wide text-faint", index === 0 ? "pt-1" : "pt-2.5")}>
              {heading}
            </div>
          )}
          <div
            id={`${listId}-${index}`}
            role="option"
            aria-selected={index === active}
            data-chosen={chosen ? "" : undefined}
            onMouseEnter={() => setActive(index)}
            onClick={() => pick(item)}
            className={cn(
              "flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm",
              index === active && "bg-glass-hover",
            )}
          >
            {renderItem(item)}
            {chosen && <Check className="size-4 shrink-0 text-spot-text" aria-hidden />}
          </div>
          </div>
        )
      })}
      {results.length === 0 && empty}
    </div>,
    placement.container,
  )
}

/** A row of the menu: its icon or thumbnail, its name, its command and one line about it. */
export function TextMenuRow({ icon, name, command, description }: { icon: ReactNode; name: string; command: string; description: string }) {
  return (
    <>
      {icon}
      <span className="min-w-0 flex-1">
        <span className="flex min-w-0 items-baseline gap-2">
          <span className="max-w-[75%] shrink-0 truncate font-medium text-ink">{name}</span>
          <span className="min-w-0 truncate font-mono text-xs text-faint">{command}</span>
        </span>
        <span className="block truncate text-xs text-dim">{description}</span>
      </span>
    </>
  )
}
