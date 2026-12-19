/**
 * Grow a textarea to fit its content without disturbing the scroll position.
 *
 * Reading a textarea's natural height in JS means collapsing it first
 * (`height = "auto"`) so `scrollHeight` reports the content rather than the
 * current box. That collapse is not free: while the element is short, every
 * scrollable ancestor's content height shrinks with it, the browser clamps their
 * `scrollTop` to the new maximum, and putting the height back does NOT put the
 * scroll back. With a long post and the caret in the middle, that turns every
 * keystroke into a jump to the top (measured in Chrome: ancestor scrollTop
 * 400 -> 0).
 *
 * So the collapse is avoided wherever possible and repaired where it isn't:
 *
 * - Browsers with `field-sizing: content` size the element in CSS, on the
 *   element's own layout, with no collapse and no JS. Pair this helper with the
 *   `field-sizing-content` class and it correctly does nothing there.
 * - Everywhere else (Firefox today), the ancestors are recorded before the
 *   collapse and restored after it.
 *
 * A capped mode forces JS sizing even in CSS-capable browsers and restores the
 * textarea scroll too. Chat inputs use it without a field-sizing class.
 *
 * Only ancestors that can actually scroll are touched, and each is restored to
 * the exact value it had, so this can run on every keystroke.
 */
export interface AutoSizeTextareaOptions {
  /** Forces JS sizing for fields without field-sizing-content; caps their box. */
  maxHeight: number;
}

export function autoSizeTextarea(el: HTMLTextAreaElement | null, options?: AutoSizeTextareaOptions): void {
  if (!el) return;
  // CSS already sizes the field — writing an inline height here would override
  // it and hand the collapse back to JS for every later call.
  if (!options && typeof CSS !== "undefined" && CSS.supports?.("field-sizing", "content")) return;

  const scrollers: Array<[Element, number]> = [];
  for (let node = el.parentElement; node; node = node.parentElement) {
    if (node.scrollHeight > node.clientHeight) scrollers.push([node, node.scrollTop]);
  }
  const documentTop = window.scrollY;
  const textareaTop = el.scrollTop;

  el.style.height = "auto";
  const contentHeight = el.scrollHeight;
  el.style.height = `${options ? Math.min(contentHeight, options.maxHeight) : contentHeight}px`;
  if (options) {
    el.style.overflowY = contentHeight > options.maxHeight ? "auto" : "hidden";
    if (el.scrollTop !== textareaTop) el.scrollTop = textareaTop;
  }

  for (const [node, scrollTop] of scrollers) {
    if (node.scrollTop !== scrollTop) node.scrollTop = scrollTop;
  }
  if (window.scrollY !== documentTop) window.scrollTo(window.scrollX, documentTop);
}
