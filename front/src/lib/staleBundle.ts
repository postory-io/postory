/**
 * Recovery from a bundle that outlived its deploy.
 *
 * A tab left open across a deploy keeps executing the OLD JavaScript. Two things
 * then break:
 *
 *  1. A lazily-loaded chunk 404s, because `next build` hashes chunk names and the
 *     previous build's files are gone (`Failed to load chunk /_next/static/…`).
 *  2. Worse and quieter: that old code keeps calling the API. When a response
 *     shape changes in the same release — say a bare array becomes an object —
 *     the stale bundle crashes on data the new server is perfectly entitled to
 *     send (`I.find is not a function`, soon after that tab's chunk 404).
 *
 * We already *reported* (1) and never acted on it, so the tab stayed broken until
 * the user happened to reload. Reloading on the first chunk failure fixes both:
 * the document is re-fetched, the new bundle loads, and the shape mismatch that
 * would have followed never happens.
 *
 * Reloading is only ever safe if it cannot loop, so it is guarded twice: a
 * recognised stale-bundle signature is required, and at most one reload happens
 * per cooldown window. If a reload does NOT fix it (a genuinely broken build, an
 * offline user), the second failure falls through to the normal error UI instead
 * of cycling the page.
 *
 * The cooldown alone cannot say *why* it blocked a reload, and the two reasons
 * need opposite handling:
 *
 *  - Blocked because THIS page already started reloading. Turbopack reports one
 *    dead chunk two or three times within a second, so every failure after the
 *    first is a duplicate of an error we are already recovering from, on a
 *    document that is about to be replaced. Reporting it says nothing.
 *  - Blocked because a PREVIOUS page instance reloaded and the failure came
 *    back anyway. That one matters — the reload did not fix it — and must still
 *    be reported.
 *
 * `reloadStartedHere` separates them: it is module state, so it resets on every
 * real document load, which is exactly the boundary between the two cases.
 *
 * It only ever decides whether to *report*. The cooldown remains the sole guard
 * on reloading, so a tab left open long enough to outlive the cooldown and then
 * meet a genuinely new stale bundle still rescues itself.
 */

const RELOAD_KEY = "postory.staleBundleReloadedAt";
const COOLDOWN_MS = 60_000;

/**
 * Whether this document already began reloading. Module scope on purpose: a
 * reload replaces the document and resets it, so it is true only for the
 * duplicate failures that follow a reload we ourselves started.
 */
let reloadStartedHere = false;

/**
 * Whether this looks like old code failing to fetch a file the deploy removed.
 *
 * Deliberately narrow: a generic network error must NOT reload the page. These
 * are the signatures browsers actually emit for a missing/failed module — the
 * webpack/Next `ChunkLoadError`, and the native ESM dynamic-import failures from
 * Chromium, Firefox and Safari respectively.
 */
export function isStaleBundleError(value: unknown): boolean {
  const err = value as { name?: unknown; message?: unknown } | null | undefined;
  if (err && typeof err === "object" && err.name === "ChunkLoadError") return true;

  const message =
    err && typeof err === "object" && typeof err.message === "string"
      ? err.message
      : typeof value === "string"
        ? value
        : "";
  if (!message) return false;

  return (
    /ChunkLoadError/i.test(message) ||
    /Loading chunk \S+ failed/i.test(message) ||
    /Failed to load chunk/i.test(message) ||
    /Failed to fetch dynamically imported module/i.test(message) ||
    /error loading dynamically imported module/i.test(message) ||
    /Importing a module script failed/i.test(message)
  );
}

/**
 * Reload once to pick up the current deploy. Returns whether a reload started.
 *
 * Returns false — never reloading — when the cooldown is still active or when
 * sessionStorage is unavailable (private mode, blocked storage). Losing the
 * guard means losing the loop protection, so in that case we prefer a broken
 * page over a page that reloads forever.
 */
export function recoverFromStaleBundle(): boolean {
  if (typeof window === "undefined") return false;

  let store: Storage;
  try {
    store = window.sessionStorage;
    const last = Number(store.getItem(RELOAD_KEY) ?? 0);
    if (Number.isFinite(last) && last > 0 && Date.now() - last < COOLDOWN_MS) {
      return false;
    }
    store.setItem(RELOAD_KEY, String(Date.now()));
  } catch {
    return false;
  }

  reloadStartedHere = true;
  window.location.reload();
  return true;
}

/**
 * Handle a possible stale-bundle error. Returns whether the caller should stay
 * silent — i.e. we are recovering from it and reporting would add nothing.
 *
 * True means either a reload just started, or one already started for this
 * document and this is a duplicate of the failure that triggered it. False
 * means report it: not a stale-bundle signature at all, storage is unavailable
 * so we could not guard a reload, or a previous page instance already reloaded
 * and the failure survived it — the case actually worth looking at.
 */
export function recoverIfStaleBundle(value: unknown): boolean {
  if (!isStaleBundleError(value)) return false;
  if (recoverFromStaleBundle()) return true;
  return reloadStartedHere;
}

/** Test-only: clear the per-document reload latch. */
export function __resetStaleBundleLatch(): void {
  reloadStartedHere = false;
}
