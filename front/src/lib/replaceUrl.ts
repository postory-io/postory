/**
 * Replace the current URL in place (no new history entry, no scroll) for a
 * same-route, query-only change: a tab, a page, a search, the picked account.
 *
 * Not `router.replace`: after a HARD load of a prerendered static page with a
 * query (a direct open, a reload), Next 16.2's router ignores every
 * replace/push to the same route, so the URL and `useSearchParams` never moved
 * . Next patches `history.replaceState` to sync its router, so
 * `useSearchParams` and `usePathname` follow.
 *
 * The state is `null` on purpose: Next's patch passes a state carrying its own
 * `__NA` marker straight through without syncing the router.
 *
 * Next installs that patch in the app router's own effect, which runs AFTER a
 * page's effects in the hydration commit. A click handler runs later, so it
 * calls this directly; a write that can come from an effect on mount passes
 * `{ deferred: true }` to run after that commit, on the patched function.
 */
export function replaceUrl(url: string, options: { deferred?: boolean } = {}): void {
  const apply = () => window.history.replaceState(null, "", url);
  if (options.deferred) window.setTimeout(apply, 0);
  else apply();
}
