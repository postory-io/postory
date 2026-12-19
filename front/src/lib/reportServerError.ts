import { analyticsConfigured, getAnalyticsClient } from "@/lib/analytics-server";

/**
 * Report a server-side failure that was CAUGHT rather than thrown.
 *
 * `instrumentation.ts`'s `onRequestError` only fires for errors that escape a
 * render — but the house pattern on the Node side is to catch a failed backend
 * fetch and degrade gracefully: `notFound()`, an empty listing, a fallback page.
 * Those never throw, so nothing reported them, and the analytics library is browser-only
 * so the client couldn't see them either. The result was a whole class of
 * user-visible breakage (a paid share link rendering 404, /blog rendering empty
 * at HTTP 200) that produced no signal at all (T57–T61, root cause R3).
 *
 * Guards mirror `instrumentation.ts` exactly:
 *   - nodejs runtime only (the analytics library cannot run on edge)
 *   - production only (`next dev` shares the prod token, so dev-server noise —
 *     stale Turbopack chunks, half-saved files — would land as real issues)
 *   - token must be configured
 *
 * Never throws and never rejects: a reporting failure must not turn a degraded
 * page into a broken one. Callers may `void` it.
 *
 * @param context short label of what failed, e.g. "blog tag page: fetch posts"
 * @param error   the caught value
 * @param props   extra searchable properties (slug, status, route…)
 */
export async function reportServerError(
  context: string,
  error: unknown,
  props: Record<string, unknown> = {},
): Promise<void> {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  if (process.env.NODE_ENV !== "production") return;
  if (!analyticsConfigured()) return;

  try {
    const analytics = getAnalyticsClient();
    const err = error instanceof Error ? error : new Error(String(error));
    // `context` is the searchable part: a server-side stack resolves to a
    // bundled chunk, so without it every one of these looks the same in the
    // issue list.
    analytics.captureException(err, "frontend-server", {
      source: "frontend-server",
      error_origin: "caught",
      context,
      ...props,
    });
    await analytics.flush();
  } catch {
    // Never throw from the reporter.
  }
}

// `Symbol.for`, not a module-local symbol or WeakSet: instrumentation.ts is
// bundled apart from the app's server components, so only the global symbol
// registry is shared between the page that marks and the hook that reads.
const REPORTED = Symbol.for("postory.serverErrorReported");

/**
 * Mark an error its call site has already reported (with `reportServerError`,
 * typically once per window) before rethrowing it, so `onRequestError` does not
 * capture it a second time on every request. For a failure an attacker can
 * repeat per request — /blog under a 429 storm — the page's window is the only
 * bound on product analytics volume.
 *
 * Returns the error to throw: the original when it is an `Error` (its stack,
 * status and cause kept), else one wrapping it.
 */
export function markServerErrorReported(error: unknown): Error {
  const err = error instanceof Error ? error : new Error(String(error));
  Object.defineProperty(err, REPORTED, { value: true });
  return err;
}

export function isServerErrorReported(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    (error as { [REPORTED]?: unknown })[REPORTED] === true
  );
}
