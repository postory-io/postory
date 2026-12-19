/**
 * The one server-side fetch to our own API.
 *
 * SSR/ISR reaches the backend over the container network — `API_URL`, i.e.
 * `http://back:5551` (see `getServerApiBase`). Every server component, route
 * handler and metadata function that reads our API was calling bare `fetch`
 * with no retry, so a connection refused at that address was a rendered 404, an
 * empty sitemap or a degraded page.
 *
 * Kept out of `services/api.ts` deliberately, for the same reason `apiBase.ts`
 * is: that module imports the analytics library and clears a cookie at import time, so it
 * cannot be pulled into a server component. This file has no imports at all.
 */

/**
 * WHY A RETRY EXISTS HERE AT ALL — the Docker-DNS mechanism.
 *
 * A zero-downtime backend swap starts a standby container and then recreates the
 * primary. Both join the `back` network alias, and Docker's embedded DNS has no
 * `down` marker and no readiness gate — unlike an nginx upstream, an alias
 * member is published the moment the container attaches, not when the process
 * inside it binds its port. So the standby is in the alias before uvicorn
 * listens, and the recreated primary rejoins before it is ready.
 *
 * A lookup round-robins across the A records, so during that window roughly
 * half of SSR fetches land on a container that is not accepting yet and the
 * connection is refused. A shared `back` alias alone only turns one ~100%
 * outage window into two ~50% windows. The single retry below is what actually
 * closes it, because the OTHER A record is almost always the ready one.
 *
 * Do not "clean this up" as a redundant retry: nothing upstream of SSR retries
 * for us. A reverse proxy's retry covers the browser's path to `front`, not
 * `front`'s own path to `back`.
 */


const RETRYABLE_CONNECT_ERROR_CODE = "ECONNREFUSED";

/**
 * One retry, and a very short one on purpose.
 *
 * This is NOT a wait-for-recovery backoff — nothing recovers in 25 ms. The
 * second A record is already serving; all the pause has to buy is a fresh DNS
 * lookup (Node caches none) landing on the other record instead of a tight,
 * same-tick re-dial of the address that just refused us. Anything longer would
 * add latency to a page render for no benefit: if BOTH containers are refusing,
 * the deploy is broken and the caller should hear about it now, not in a second.
 */
const CONNECT_RETRY_DELAY_MS = 25;

/** How deep to walk `cause` before giving up. Undici nests two levels at most. */
const MAX_CAUSE_DEPTH = 5;

/**
 * True when `error` is (or wraps) a refused connection.
 *
 * `fetch` REJECTS on a connect failure rather than returning a status, so the
 * 502/503/504 branch in `services/api.ts` never sees this class. Node surfaces
 * it as `TypeError: fetch failed` whose `cause` is either an `Error` carrying
 * `code: "ECONNREFUSED"` or — when the host resolved to several addresses — an
 * `AggregateError` whose `errors` each carry it.
 */
export function isConnectRefused(error: unknown, depth = 0): boolean {
  if (depth > MAX_CAUSE_DEPTH || typeof error !== "object" || error === null) return false;

  const candidate = error as { code?: unknown; errors?: unknown; cause?: unknown };
  if (candidate.code === RETRYABLE_CONNECT_ERROR_CODE) return true;

  // AggregateError: one entry per address the name resolved to.
  if (Array.isArray(candidate.errors)) {
    if (candidate.errors.some((inner) => isConnectRefused(inner, depth + 1))) return true;
  }

  return "cause" in candidate && isConnectRefused(candidate.cause, depth + 1);
}

/** `RequestInit` plus Next's own per-request cache directives. */
type ServerFetchInit = RequestInit & {
  next?: { revalidate?: number | false; tags?: string[] };
};

function isReplayableMethod(init: ServerFetchInit | undefined): boolean {
  const method = (init?.method ?? "GET").toUpperCase();
  return method === "GET" || method === "HEAD";
}

/**
 * `fetch` for server-side calls to our own API, retried once when the
 * connection is refused.
 *
 * Bounded three ways, so it can never turn one write into two:
 *  1. only GET/HEAD is replayed — a POST/PUT/PATCH/DELETE rejection is rethrown
 *     untouched, exactly as bare `fetch` behaves;
 *  2. only `ECONNREFUSED` — nothing was written to a socket, so no backend saw
 *     the request (see `RETRYABLE_CONNECT_ERROR_CODE`);
 *  3. exactly one extra attempt. A second failure propagates to the caller,
 *     which is what every call site's existing `catch` already handles.
 *
 * Everything else — a timeout, a DNS failure, an HTTP error status — is passed
 * through unchanged. This wrapper never inspects `response.status`.
 */
export async function serverApiFetch(
  url: string,
  init?: ServerFetchInit
): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch (error) {
    if (!isReplayableMethod(init) || !isConnectRefused(error)) throw error;
    await new Promise((resolve) => setTimeout(resolve, CONNECT_RETRY_DELAY_MS));
    return fetch(url, init);
  }
}
