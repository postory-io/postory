/**
 * The text side of @-mentions: find the `@query` the caret is in, replace it
 * with a chosen handle, and locate the caret on screen for the popover.
 */

export interface MentionQuery {
  /** Index of the `@`. */
  start: number
  /** The caret: the end of the query. */
  end: number
  /** The text after `@` (no `@`). */
  query: string
}

/** `@` at the start or after a space or an opening bracket/quote, then a
 *  handle's characters (X `[A-Za-z0-9_]`, Bluesky adds `.` and `-`). */
const MENTION_BEFORE_CARET = /(^|[\s([{"'“‘«])@([A-Za-z0-9_][A-Za-z0-9_.-]{0,63})$/u

/** The `@query` ending at `caret`, or null when the caret is not in one. */
export function mentionQueryAt(value: string, caret: number): MentionQuery | null {
  const match = MENTION_BEFORE_CARET.exec(value.slice(0, caret))
  if (!match) return null
  const query = match[2]
  return { start: caret - query.length - 1, end: caret, query }
}

/** `value` with the query replaced by `@handle ` and the caret after it. */
export function insertMention(
  value: string,
  at: MentionQuery,
  handle: string,
): { value: string; caret: number } {
  const inserted = `@${handle} `
  // A space already after the query is reused, not doubled.
  const rest = value.slice(at.end).replace(/^ /, "")
  return { value: value.slice(0, at.start) + inserted + rest, caret: at.start + inserted.length }
}

/** Set a controlled textarea's value the way typing does, so React's
 *  `onChange` sees it (any owner state updates as if the user typed). */
export function typeInto(el: HTMLTextAreaElement, value: string, caret: number) {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set
  if (setter) setter.call(el, value)
  else el.value = value
  el.dispatchEvent(new Event("input", { bubbles: true }))
  el.focus()
  el.setSelectionRange(caret, caret)
}

const MIRRORED = [
  "box-sizing", "width", "border-top-width", "border-right-width", "border-bottom-width",
  "border-left-width", "padding-top", "padding-right", "padding-bottom", "padding-left",
  "font-style", "font-variant", "font-weight", "font-stretch", "font-size", "line-height",
  "font-family", "text-align", "text-transform", "text-indent", "letter-spacing",
  "word-spacing", "tab-size",
]

/** Where the caret at `position` is, relative to the textarea's box: a hidden
 *  mirror with the same text metrics, measured at a marker span. */
export function caretOffset(
  el: HTMLTextAreaElement,
  position: number,
): { top: number; left: number; height: number } {
  const style = window.getComputedStyle(el)
  const mirror = document.createElement("div")
  for (const prop of MIRRORED) mirror.style.setProperty(prop, style.getPropertyValue(prop))
  Object.assign(mirror.style, {
    position: "absolute", visibility: "hidden", top: "0", left: "-9999px",
    whiteSpace: "pre-wrap", overflowWrap: "break-word", overflow: "hidden",
  })
  mirror.textContent = el.value.slice(0, position)
  const marker = document.createElement("span")
  marker.textContent = el.value.slice(position) || "."
  mirror.appendChild(marker)
  document.body.appendChild(mirror)
  const lineHeight = parseFloat(style.lineHeight) || (parseFloat(style.fontSize) || 16) * 1.4
  const offset = {
    top: marker.offsetTop - el.scrollTop,
    left: marker.offsetLeft - el.scrollLeft,
    height: lineHeight,
  }
  document.body.removeChild(mirror)
  return offset
}

/** The least a caret's list keeps of its height: two rows and the edge of a third, so it shows it scrolls. */
const LEAST_LIST_PX = 96

/**
 * The side of the caret its list opens on and the tallest it may be there, in what is seen of
 * the page: a phone's keyboard, or a phone on its side, leaves less than the list's full height.
 */
export function caretListSide(caretTop: number, caretBottom: number, fullPx: number): { above: boolean; maxHeight: number } {
  const viewport = window.visualViewport
  const seenTop = viewport?.offsetTop ?? 0
  const over = caretTop - seenTop - 12
  const under = seenTop + (viewport?.height ?? window.innerHeight) - caretBottom - 12
  const above = under < fullPx && over > under
  return { above, maxHeight: Math.max(LEAST_LIST_PX, Math.min(fullPx, above ? over : under)) }
}
