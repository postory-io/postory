/**
 * Page Visibility control for tests.
 *
 * Every poll in this app pauses while the tab is hidden, and jsdom's
 * `document.visibilityState` is a getter on `Document.prototype` that cannot be
 * assigned. Each suite used to re-derive the same `defineProperty` dance, and a
 * suite that forgot to restore it leaks "hidden" into every test after it —
 * which shows up as an unrelated poll that never fires.
 *
 * `setHidden` installs the override and remembers how to undo it;
 * `restoreVisibility` puts the prototype's own descriptor back and is safe to
 * call when nothing was installed. Pair them in `afterEach`.
 */

let restore: (() => void) | null = null;

/** Force `document.visibilityState`. Does NOT fire the event — see `fireVisibilityChange`. */
export function setHidden(hidden: boolean): void {
  const descriptor = Object.getOwnPropertyDescriptor(Document.prototype, "visibilityState");
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => (hidden ? "hidden" : "visible"),
  });
  // Captured once, from the first install: a second `setHidden` in the same
  // test would otherwise capture our own override as "the original".
  if (!restore) {
    restore = () => {
      delete (document as unknown as Record<string, unknown>).visibilityState;
      if (descriptor) Object.defineProperty(Document.prototype, "visibilityState", descriptor);
    };
  }
}

/** Undo whatever `setHidden` installed. No-op if nothing was installed. */
export function restoreVisibility(): void {
  restore?.();
  restore = null;
}

/** The event the browser fires after the state flips. */
export function fireVisibilityChange(): void {
  document.dispatchEvent(new Event("visibilitychange"));
}

/** `setHidden` + the event, which is what a real tab switch does. */
export function goHidden(): void {
  setHidden(true);
  fireVisibilityChange();
}

export function goVisible(): void {
  setHidden(false);
  fireVisibilityChange();
}
