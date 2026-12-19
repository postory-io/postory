"use client";

import { useEffect } from "react";

/**
 * Clear "we are redirecting away" state when the user comes back.
 *
 * A full-document OAuth handoff (`window.location.assign(auth_url)`) leaves the
 * React tree frozen mid-flight: whatever flag disabled the button that started
 * the redirect is still set when the document is torn down. Press Back and the
 * browser restores that document from the bfcache with its state intact — so the
 * button stays disabled and the spinner keeps spinning, with nothing left to
 * finish it. Every connect button on the page is dead until a hard reload.
 *
 * `pageshow` is the signal, and `api.ts` already leans on it for exactly this
 * reason (it clears `isNavigatingAway` there). Reset unconditionally rather than
 * only on `event.persisted`: the event fires just twice in a document's life —
 * once when it finishes loading, once when it is restored — and on a fresh load
 * the flag is already clear, so an unconditional reset costs nothing and does
 * not depend on `persisted` being reported.
 *
 * Deliberately NOT `visibilitychange`: switching tabs while the redirect is
 * still in flight would clear the flag under a navigation that is about to
 * happen anyway, and it would also fire for a popup-based flow whose spinner is
 * supposed to keep running while the popup is open.
 */
export function useResetOnPageRestore(reset: () => void): void {
  useEffect(() => {
    window.addEventListener("pageshow", reset);
    return () => window.removeEventListener("pageshow", reset);
  }, [reset]);
}
