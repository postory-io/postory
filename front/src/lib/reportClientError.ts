import analytics from "@/lib/analytics";

import { FileChangedError } from "@/lib/fileChanged";
import { ApiError, isApiNetworkFailure } from "@/services/api";

/** True for a fetch() that never reached the server (offline, DNS, TLS, CORS,
 *  or a request the browser aborted mid-navigation) — an error the API client
 *  marked where its fetch rejected, never matched by the browser's message.
 * Already reported exactly once by reportFetchNetworkFailure()
 *  inside services/api.ts, which filters the benign cases, so a catch site must
 *  not re-log it. Exported so callers can decide whether a failed load is worth
 *  retrying. */
export function isFetchNetworkError(e: unknown): boolean {
  return isApiNetworkFailure(e);
}

function isAbortError(e: unknown): boolean {
  return (
    (e instanceof DOMException && e.name === "AbortError") ||
    (e instanceof Error && e.name === "AbortError")
  );
}

/**
 * Surface an UNEXPECTED client-side error to product analytics (via the console.error
 * interceptor in components/ErrorReporter.tsx).
 *
 * Deliberately a no-op for errors that are *already* tracked elsewhere, so
 * catch-then-toast / catch-then-empty-state sites can call this freely without
 * inflating the error quota or creating duplicate issues:
 *
 *   - ApiError                → 4xx is expected business logic (validation /
 *                               auth / limits) and 5xx is captured by the
 *                               backend's global exception handler.
 *                               services/api.ts deliberately reports neither.
 *   - Network fetch TypeError → already reported by reportFetchNetworkFailure(),
 *                               which knows whether it was a real outage or just
 *                               a request the browser aborted mid-navigation.
 *   - FileChangedError        → the picked file changed on the disk: worded for the
 *                               user, who picks it again.
 *   - AbortError              → a cancelled in-flight request, not a failure.
 *
 * What remains are real client-side bugs (bad state transforms, date math, JSON
 * parsing) that would otherwise vanish behind a toast or an empty state.
 *
 * @param context short label of the operation, e.g. "load skills"
 * @param e       the caught error
 */
export function reportClientError(context: string, e: unknown): void {
  if (e instanceof ApiError) return;
  if (isFetchNetworkError(e)) return;
  if (isAbortError(e)) return;
  if (e instanceof FileChangedError) return;
  // ErrorReporter intercepts console.error and forwards it to product analytics with the
  // page URL + the Error's stack, so `context` tells us what actually broke.
  console.error(context, e);
}


export function captureUnexpectedError(
  e: unknown,
  props?: Record<string, unknown>,
): void {
  if (e instanceof ApiError) return;
  if (isFetchNetworkError(e)) return;
  if (isAbortError(e)) return;
  analytics.captureException(e, props);
}
