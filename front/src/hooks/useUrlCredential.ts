"use client";

import { useEffect, useState } from "react";

/**
 * Read a one-time credential out of the URL, then scrub it from the address bar.
 *
 * Password-reset and email-verification tokens used to arrive as `?token=…`,
 * which meant a live account-takeover credential was written into the nginx
 * access log, the Cloudflare edge log, and product analytics' `$current_url`.
 * The emails now put it in the **fragment**, which browsers never send to a
 * server — so the origin and the CDN never see it at all.
 *
 * Three things have to be true for that to actually help:
 *
 * 1. The query string is still accepted. Every reset link already sitting in
 *    someone's inbox may use `?token=`; the backend validates expiry.
 * 2. The value is scrubbed from the visible URL immediately, so a later
 *    pageview, a copied URL, or a `$referrer` on the next navigation cannot
 *    carry it. `replaceState` leaves no history entry to go back to.
 * 3. It is read on the client only. There is no SSR pass that can see a
 *    fragment anyway, and the query fallback must not be rendered into HTML.
 *
 * Returns `undefined` until the first client effect has run, so callers can
 * tell "still reading" from "definitively absent" and not flash an error card
 * at someone holding a perfectly good link.
 */
export function useUrlCredential(
  key: string = "token",
  allowQuery: boolean = true,
): string | null | undefined {
  const [value, setValue] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    const readCredential = () => {
      const url = new URL(window.location.href);
      const hashParams = new URLSearchParams(url.hash.slice(1));
      const fromHash = hashParams.get(key);
      const fromQuery = url.searchParams.get(key);
      const found = fromHash || (allowQuery ? fromQuery : null);

      // A StrictMode remount reads the scrubbed URL. An ordinary #anchor
      // navigation has no credential either. Keep the last captured value.
      setValue(previous => found || previous || null);
      if (!hashParams.has(key) && !url.searchParams.has(key)) return;

      // Scrub both locations, including a query credential this page rejects.
      url.searchParams.delete(key);
      hashParams.delete(key);
      url.hash = hashParams.toString();
      window.history.replaceState(
        window.history.state,
        "",
        `${url.pathname}${url.search}${url.hash}`,
      );
    };

    readCredential();
    window.addEventListener("hashchange", readCredential);
    return () => window.removeEventListener("hashchange", readCredential);
  }, [allowQuery, key]);

  return value;
}
