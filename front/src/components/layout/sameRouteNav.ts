import type { MouseEvent } from "react";

/**
 * A nav link's click on the page already open, when only its query or hash
 * differs: navigates by `window.history.pushState` and returns
 * true; any other click returns false and is left to next/link.
 *
 * Why: a static App Router page hard-loaded with a query (a direct open or a
 * reload of `/app/settings?tab=channels`) makes Next 16.2's router
 * ignore every push/replace to the same route, so the sidebar link to that page
 * did nothing (per-page fixes). Next
 * patches pushState once hydrated: `useSearchParams` follows the new URL, and
 * the entry carries Next's history state, so Back returns to the query.
 * The app's pages read the query on the client only, so no server data is
 * skipped by not refetching.
 */
export function navigateSameRoute(event: MouseEvent<HTMLAnchorElement>, href: string): boolean {
  if (
    event.defaultPrevented ||
    event.button !== 0 ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey ||
    (event.currentTarget.target && event.currentTarget.target !== "_self")
  ) {
    return false;
  }
  const here = window.location;
  const to = new URL(href, here.href);
  if (to.origin !== here.origin || to.pathname !== here.pathname) return false;
  // The very URL already open: nothing to change, next/link does what it does.
  if (to.search === here.search && to.hash === here.hash) return false;
  event.preventDefault();
  window.history.pushState(null, "", to.pathname + to.search + to.hash);
  return true;
}
