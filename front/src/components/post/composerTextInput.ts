import { toggleSelectionStyle, type UnicodeStyle } from "@/lib/unicodeFormat"

/**
 * Text edits a part card's B/I/U and emoji make in its text box, and the
 * composer modal's ⌘B/I/U in whichever of its boxes the user is in, without
 * the box knowing about them: the new value goes through the box's own
 * onChange (the native setter plus an input event, as typing does), then the
 * selection is put back.
 */

const MODAL = '[data-testid="composer-modal"]'

/** A text box of the composer modal its ⌘B/I/U may write into. */
export function isComposerTextBox(element: Element | null): element is HTMLTextAreaElement {
  return element instanceof HTMLTextAreaElement && !element.disabled && !element.readOnly
    && !!element.closest(MODAL) && !element.closest("[data-no-format]")
}

function writeValue(box: HTMLTextAreaElement, value: string, start: number, end: number) {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set
  setter?.call(box, value)
  box.dispatchEvent(new Event("input", { bubbles: true }))
  box.focus({ preventScroll: true })
  // Set now, so a key typed at once lands there, and again after React's
  // re-render of the controlled value, which may move it.
  box.setSelectionRange(start, end)
  requestAnimationFrame(() => box.setSelectionRange(start, end))
}

/** Bold, italic or underline on the selection (or the word at the cursor), toggling. */
export function applyStyle(box: HTMLTextAreaElement, style: UnicodeStyle) {
  let start = box.selectionStart
  let end = box.selectionEnd
  if (start === end) {
    // No selection: the word under the cursor is styled and the caret stays a
    // caret at the same place in it, so typing goes on instead of replacing it.
    const caret = start
    const before = box.value.slice(0, start).match(/\S+$/u)?.[0] ?? ""
    const after = box.value.slice(end).match(/^\S+/u)?.[0] ?? ""
    start -= before.length
    end += after.length
    if (start === end) return
    const next = toggleSelectionStyle(box.value, start, end, style, caret)
    const at = next.caret ?? next.end
    writeValue(box, next.text, at, at)
    return
  }
  const next = toggleSelectionStyle(box.value, start, end, style)
  writeValue(box, next.text, next.start, next.end)
}

/** `text` at the cursor (replacing a selection), the cursor after it. */
export function insertText(box: HTMLTextAreaElement, text: string) {
  const start = box.selectionStart
  const end = box.selectionEnd
  const value = box.value.slice(0, start) + text + box.value.slice(end)
  const caret = start + text.length
  writeValue(box, value, caret, caret)
}
