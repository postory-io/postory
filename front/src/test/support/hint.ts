import { fireEvent, screen } from "@testing-library/react";

/**
 * The text of the Hint/Tooltip (`@/components/ui/tooltip`) on `el`, or null
 * when it has none. Opens it the keyboard's way — a focus that bubbles to the
 * trigger, which may be `el` or a span Hint wraps around it — reads the bubble
 * and closes it again. A key goes first: a focus a pointer led to opens no
 * hint. A `clipped` Hint stays shut in jsdom: nothing measures as cut off there.
 */
export function hintOf(el: Element): string | null {
  fireEvent.keyDown(document.body, { key: "Shift" });
  fireEvent.focusIn(el);
  const text = screen.queryByRole("tooltip")?.textContent ?? null;
  fireEvent.focusOut(el);
  return text;
}
