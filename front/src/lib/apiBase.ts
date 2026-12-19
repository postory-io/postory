/**
 * Where the API lives, resolved once so every caller agrees.
 *
 * This used to be inlined as `process.env.NEXT_PUBLIC_API_URL || ""` at half a
 * dozen call sites, which was harmless only while the variable held an absolute
 * origin. It no longer does: dev sets it to "/" (same-origin, so the app works
 * from the ngrok tunnel where an absolute http://localhost:5551 is unreachable),
 * and `"/" + "/api/x"` is a protocol-relative "//api/x" — a request to the host
 * literally named `api`. Nothing to do with the environment being wrong; the
 * concatenation is.
 *
 * Kept out of `services/api.ts` deliberately: that module imports the analytics library and
 * clears a cookie at import time, so it cannot be pulled into a server
 * component just to learn a hostname.
 */

/**
 * Base to prefix onto an endpoint path. May be "" (same-origin).
 *
 * Server-side, `API_URL` wins: SSR reaches the backend over the container
 * network, not through the browser's proxy.
 */
export function getApiBase(): string {
  if (typeof window === "undefined" && process.env.API_URL) {
    return process.env.API_URL;
  }
  const base = process.env.NEXT_PUBLIC_API_URL;
  // "/" means same-origin: `/api/*` is proxied to the backend by next.config's
  // dev rewrite, and by nginx in production. That is the only base that works
  // from an origin other than localhost — an absolute http://localhost:5551 is
  // blocked outright when the page is served over the HTTPS ngrok tunnel, which
  // is where OAuth redirect URIs have to land in dev.
  //
  // It has to be "/" rather than the empty string: Next drops an empty
  // NEXT_PUBLIC_* value at inline time, so `NEXT_PUBLIC_API_URL=` reaches the
  // browser as undefined and silently takes the localhost fallback below.
  // Endpoints already start with "/", so the base is normalised to "" — leaving
  // it as "/" would build protocol-relative "//api/…" URLs.
  //
  // UNDEFINED (never configured — tests, a bare checkout) still falls back to
  // the local backend, so nothing that doesn't set the var changes behaviour.
  if (!base) return "http://localhost:5551";
  return base.replace(/\/+$/, "");
}

/**
 * Absolute origin for URLs we hand to somebody else's fetcher — og:image, in
 * practice, which X and Slack resolve from their own servers with no notion of
 * our page's origin. A relative base is useless there, so it falls back to the
 * local backend rather than emitting something unresolvable.
 *
 * `API_URL` is deliberately not consulted: it is the container-network address,
 * which nobody outside the compose network can reach.
 */
export function getPublicApiBase(): string {
  return absoluteOrLocalhost(process.env.NEXT_PUBLIC_API_URL);
}

/**
 * Absolute origin for fetches made *by the server* — sitemap, llms.txt, SSR of
 * the public share pages. `fetch` has no page to resolve a relative URL
 * against there, so the base must be absolute even in dev, where
 * `NEXT_PUBLIC_API_URL` is same-origin "/".
 */
export function getServerApiBase(): string {
  return process.env.API_URL || absoluteOrLocalhost(process.env.NEXT_PUBLIC_API_URL);
}

function absoluteOrLocalhost(value: string | undefined): string {
  const base = (value || "").replace(/\/+$/, "");
  return /^https?:\/\//i.test(base) ? base : "http://localhost:5551";
}
