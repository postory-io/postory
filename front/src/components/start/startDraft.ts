/**
 * The Home composer's unsent message across a credit purchase:
 * "Buy credits" at 0 credits stashes it in this tab before the checkout page, and
 * Home puts it back unsent when Checkout returns there (`?credits=`), paid or
 * cancelled. Kept in sessionStorage — this tab only, never sent anywhere.
 */
const KEY = "postory.startDraft";

export function stashStartDraft(text: string): void {
  try {
    if (text.trim()) window.sessionStorage.setItem(KEY, text);
    else window.sessionStorage.removeItem(KEY);
  } catch {
    // Storage off (private mode, quota): the message only lives in the composer.
  }
}

/** The stashed message, once: reading it removes it. */
export function takeStartDraft(): string | null {
  try {
    const text = window.sessionStorage.getItem(KEY);
    window.sessionStorage.removeItem(KEY);
    return text && text.trim() ? text : null;
  } catch {
    return null;
  }
}
