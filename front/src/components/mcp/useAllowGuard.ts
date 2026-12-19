import { useCallback, useEffect, useRef } from "react";

/** A click on Allow this soon after the page came forward was not meant for it. */
export const ALLOW_GUARD_MS = 500;

/**
 * Double-clickjacking: another page can have the visitor double-click and bring
 * this window forward on the first click, so the second lands on Allow (no frame
 * is involved: `frame-ancestors` does not cover it). The check this returns is
 * false while Allow is not shown, and for `ALLOW_GUARD_MS` after it appears or
 * the window comes forward. The button looks and reads the same throughout.
 */
export function useAllowGuard(shown: boolean): () => boolean {
  const since = useRef<number | null>(null);

  useEffect(() => {
    if (!shown) return;
    const restart = () => {
      since.current = performance.now();
    };
    restart();
    // `focus`: a window on top closed. `visibilitychange`, `pageshow`: a tab
    // switched to, or restored from the back/forward cache with the card drawn.
    window.addEventListener("focus", restart);
    window.addEventListener("pageshow", restart);
    document.addEventListener("visibilitychange", restart);
    return () => {
      since.current = null;
      window.removeEventListener("focus", restart);
      window.removeEventListener("pageshow", restart);
      document.removeEventListener("visibilitychange", restart);
    };
  }, [shown]);

  return useCallback(
    () => since.current !== null && performance.now() - since.current >= ALLOW_GUARD_MS,
    []
  );
}
