/**
 * Retry constants and Analytics-noise classification for `apiRequest`.
 *
 * Moved out of `api.ts` unchanged. Owns the page-lifecycle module state
 * (`isNavigatingAway`, `lastHiddenAt`, `lastOfflineAt`) and the window /
 * document listeners that maintain it — exactly once, here. Must never import
 * `./api`: `api.ts` imports this module.
 */
import analytics from "@/lib/analytics";

import { whenAnalyticsReady } from "@/lib/analyticsReady";
import { scrubSensitiveUrl } from "@/lib/scrubSensitiveUrl";

// Bare gateway 5xx from nginx (backend momentarily unreachable, e.g. mid-deploy
// container swap). Transient and self-healing — retried once on idempotent GET/
// HEAD requests. 500 is deliberately excluded: it's a real application error the
// backend already captured, so retrying it just doubles the load and log noise.
// 520-523 are the same blip one hop out: Cloudflare got no usable answer from
// the origin (reset or empty reply 520, refused 521, connect timeout 522,
// unreachable 523) and the request never reached nginx: a GET's 520 is followed
// by a 200 on the next read, so a retry hides it. 524 (origin
// took >100 s) and 525/526 (origin TLS) are not blips and stay unretried.
export const TRANSIENT_UPSTREAM_STATUSES: ReadonlySet<number> = new Set([
  502, 503, 504, 520, 521, 522, 523,
]);
// Pause before each replay of a network-level TypeError — one entry per retry.
export const NETWORK_RETRY_DELAYS_MS = [700, 2000] as const;

// Server-side (SSR/ISR) fetches get a hard ceiling; browser fetches deliberately
// don't. A dead backend that still holds its port open — uvicorn's `--reload`
// parent keeps :5551 bound after the app fails to import, and nginx does the
// same mid-deploy — *accepts* the connection and never answers, so the request
// sits until undici's 300s headers timeout. Node has no default here, so one
// unreachable call froze a whole page render for minutes ("Rendering…" and
// nothing else) instead of failing the one section that needed the data.
// 15s is far above any healthy call (p99 is well under 2s) and far below the
// point where a visitor has given up.
export const SSR_FETCH_TIMEOUT_MS = 15_000;

// Endpoints that fire on their own — a timer, or a lifecycle event (mount, tab
// refocus) — rather than from a user action. "TypeError: Failed to fetch" /
// "Load failed" on these is almost always noise: tab backgrounded mid-poll, a
// network blip between polls, an SPA navigation killing inflight requests, or
// (the iOS Safari classic) a keep-alive socket that died while the app was in
// the background, so the very first request after refocus fails. We skip
// reporting network failures on these entirely — real backend outages still
// surface on user-driven requests (clicks, form submits) which share the same
// fetch wrapper.
const BACKGROUND_ENDPOINT_PATTERNS: RegExp[] = [
  /\/calendar\/timer\/active/,
  /\/api\/v1\/notifications\/unread-count/,
  /\/api\/sessions\/active-task/,
  /\/api\/publish-tasks\/status/,
  /\/api\/telegram\/status/,
  // Best-effort billing-mirror heal, fired on mount + every tab refocus of the
  // subscription page. Explicitly non-blocking (the UI keeps the last good
  // mirror), and the refocus timing makes it the single likeliest request to
  // catch a dead iOS Safari connection.
  /\/api\/billing\/sync$/,
  // Durable read of past publish failures, fired by the app-wide
  // PublishTaskProvider on mount for every authenticated page view — including
  // public pages like /blog/*, where nothing on screen relates to publishing.
  // The caller swallows the rejection outright (`catch {}`, "a future mount or
  // completed batch will retry this durable read"), so a failure is invisible to
  // the user and unactionable for us. Its sibling poll /publish-tasks/status was
  // already listed; this one fires in exactly the same places and was the
  // oversight — it raised a product analytics issue for a request nginx had
  // answered 200, on an iPhone whose keep-alive socket died client-side.
  /\/api\/publish-tasks\/failures$/,
  // Blog view-count beacon, fired from a mount effect on every article page and
  // deliberately swallowed by the caller (`recordPostView(...).catch(() => {})`).
  // Nothing user-visible depends on it, so a failure is unactionable — and it is
  // the one request on the site that unauthenticated traffic fires most, so the
  // usual suspects (tracker-blocking extensions rejecting a POST to /view before
  // it hits the network, headless scrapers, a reader closing the tab on arrival)
  // generate steady product analytics noise. A real backend outage still shows up on the
  // article's own GET and on every user-driven request.
  /\/api\/blog\/posts\/[^/]+\/view$/,
  // The guest Instant Audit result page polls its order every 3s for the whole
  // length of a run — minutes on a phone, so dozens of requests per buyer on the
  // most mobile-heavy traffic we have. Each blip raised its own product analytics exception.
  // same oversight as /publish-tasks/failures.
  // Suppressing them loses nothing: every one of these pages already reports a
  // real stall itself, after 3 CONSECUTIVE failures, via
  // `*_polling_degraded` + captureUnexpectedError — logic this reporter was
  // firing straight past on the first blip. Anchored to the bare order read, so
  // the user-driven /checkout, /confirm and /report.pdf calls on the same
  // funnel still report normally.
];

function isBackgroundEndpoint(endpoint: string): boolean {
  return BACKGROUND_ENDPOINT_PATTERNS.some((re) => re.test(endpoint));
}

// True from the moment the page starts navigating away / unloading until (if
// ever) it is restored from the bfcache. A fetch that is inflight when a
// navigation begins is aborted by the browser and rejects with a network-level
// TypeError — "Load failed" in Safari, "Failed to fetch" in Chrome — even though
// nothing is actually wrong. Because no AbortController is used, that rejection
// is a plain TypeError (not a DOMException AbortError), so it slips past the
// AbortError guard in apiRequest and looks identical to a real connectivity
// failure at the catch site. Safari is the most consistent at surfacing this on
// full-document navigations (e.g. the login form's window.location.assign("/app")
// firing while the app-wide usage-gate probe's GET /api/usage/me is still in
// flight). We flag the unloading window so reportFetchNetworkFailure can skip
// these. `beforeunload`/`pagehide` set it before the browser aborts the fetch;
// `pageshow` clears it so a bfcache-restored page reports real failures again.
// A `beforeunload` a page cancels (the composer asks before losing unsaved work)
// leaves the user on the page with no `pageshow`: their next
// press or key clears it then. That handler may run after this one, so the
// event's verdict (`defaultPrevented`, or a legacy `returnValue`) is read at
// that press, when it is final — an unload no one cancelled keeps the flag.
// A navigation that never left clears it too: Android hands an authorize link to
// the provider's app, the page stays, and it comes back into view with no
// `pagehide` since. After a `pagehide` only `pageshow` clears it: a restore from
// the bfcache turns visible first.
let isNavigatingAway = false;
let pageLeft = false;
if (typeof window !== "undefined") {
  const markLeaving = () => {
    isNavigatingAway = true;
  };
  let stayWatch: AbortController | null = null;
  window.addEventListener("pagehide", () => {
    markLeaving();
    pageLeft = true;
  });
  window.addEventListener("beforeunload", (event) => {
    markLeaving();
    stayWatch?.abort();
    const watch = (stayWatch = new AbortController());
    const onActivity = () => {
      watch.abort();
      const asked = typeof event.returnValue === "string" && event.returnValue !== "";
      if (event.defaultPrevented || asked) isNavigatingAway = false;
    };
    for (const type of ["pointerdown", "keydown"]) {
      window.addEventListener(type, onActivity, { capture: true, signal: watch.signal });
    }
  });
  window.addEventListener("pageshow", () => {
    isNavigatingAway = false;
    pageLeft = false;
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") clearFullPageNavigation();
  });

  // Next.js patches `window.fetch` on the client, and its wrapper rejects a
  // promise of its own that nothing handles whenever a signal handed to fetch is
  // aborted — so `controller.abort()` in a useEffect cleanup logs "Uncaught (in
  // promise) AbortError" no matter how carefully the caller handles the fetch.
  // Proven not to be ours: `apiRequest` swallows the abort (api.ts), the fetch
  // promise's own rejection IS handled, an abort fired AFTER the response was
  // fully read still leaks one, native fetch in a pristine iframe leaks none —
  // and nextjs.org, an unrelated Next app, reproduces it exactly.
  //
  // An unhandled AbortError is never actionable by construction: it means a
  // request was deliberately cancelled and nobody was left waiting on it. So
  // mark it handled. Scoped to the abort name only — every other unhandled
  // rejection still reaches the console, ErrorReporter and product analytics untouched.
  window.addEventListener("unhandledrejection", (event) => {
    const reason: unknown = event.reason;
    if (isAbortError(reason)) {
      event.preventDefault();
    }
  });
}

/**
 * An abort, regardless of which realm minted the exception.
 *
 * `e instanceof DOMException` is NOT reliable: a signal aborted by an
 * `AbortController` from a different realm carries that realm's DOMException,
 * and the check silently fails. jsdom + Node is exactly that pair — the guard
 * below let a real AbortError escape to every caller's `catch` there — but the
 * same mismatch is reachable in a browser through an iframe or a worker. The
 * name is the part the spec pins, so match on it.
 */
export function isAbortError(e: unknown): boolean {
  return typeof e === "object" && e !== null && (e as { name?: unknown }).name === "AbortError";
}

// `performance.now()` stamp of the last moment the document went hidden, so a
// request can ask whether the page was backgrounded at any point while it was in
// flight. `-Infinity` until it happens (never "during" any request).
//
// Mobile browsers freeze a hidden page and kill its inflight fetches, which
// reject with the same bare network TypeError as a real connectivity failure —
// there is no AbortError and no `pagehide`, so neither guard above catches it.
// The user simply locked the phone or switched apps mid-request; nothing is
// wrong with the backend. It hits slow user-driven requests hardest: one that
// runs for many seconds on a slow network is easily backgrounded mid-request,
// which would otherwise raise a "TypeError: Failed to fetch" issue.
let lastHiddenAt = -Infinity;
if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") lastHiddenAt = performance.now();
  });
}

/** Was the page hidden at any point between `startedAt` and now? */
function pageWasHiddenSince(startedAt: number): boolean {
  return (
    (typeof document !== "undefined" && document.visibilityState === "hidden") ||
    lastHiddenAt >= startedAt
  );
}

// Same idea as `lastHiddenAt`, for connectivity. `navigator.onLine` read at
// report time only answers "is the device online NOW", and by then a mobile
// radio handoff has already recovered — the phone was offline for the second or
// two that killed the fetch, is back by the time we report, and the offline
// guard below sees `onLine === true` and files the issue anyway. That is the
// residue the guard was written to drop: an issue that reads like an outage,
// has one occurrence from one visitor, and has no fix.
//
// iOS Safari is the case that matters (it does not reliably flip `onLine` for a
// cell handoff at all, so this catches only the transitions it does report), and
// the retries make the window wider still: three attempts over ~2.7 s mean the
// report can land several seconds after the drop.
let lastOfflineAt = -Infinity;
if (typeof window !== "undefined") {
  window.addEventListener("offline", () => {
    lastOfflineAt = performance.now();
  });
}

/** Was the device offline at any point between `startedAt` and now? */
function deviceWasOfflineSince(startedAt: number): boolean {
  return (
    (typeof navigator !== "undefined" && navigator.onLine === false) ||
    lastOfflineAt >= startedAt
  );
}

/**
 * Mark that a programmatic full-document navigation is starting. Call this
 * synchronously BEFORE `window.location.assign()` (see the auth redirects).
 * The pagehide/beforeunload listeners above are not always in time: iOS
 * Safari never fires beforeunload, and WebKit can reject in-flight fetches
 * when the provisional load STARTS — while pagehide only fires when it
 * COMMITS — so the "Load failed" rejection can reach the catch before either
 * listener runs and get reported as a real network failure. Setting the flag
 * at the initiation site removes that race; `pageshow` still resets it if the
 * page is restored from the bfcache.
 */
export function markFullPageNavigation(): void {
  isNavigatingAway = true;
}

/**
 * The navigation marked above is not coming: this page is still here. Requests
 * that fail from now on are real failures again. No-op once the page has left.
 */
export function clearFullPageNavigation(): void {
  if (!pageLeft) isNavigatingAway = false;
}

/**
 * Read side of `isNavigatingAway` for `apiRequest`, which lives in `api.ts`.
 * A getter rather than an exported `let`, so the flag stays owned — and only
 * written — by this module.
 */
export function isNavigatingAwayNow(): boolean {
  return isNavigatingAway;
}

/**
 * Path segments that are an id rather than part of the route. Collapsing them
 * is what makes the reported endpoint groupable.
 */
const ID_SEGMENT_RE =
  /^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d+|[0-9a-f]{20,})$/i;

/**
 * The ROUTE an endpoint belongs to — no query string, ids collapsed to `:id`.
 *
 * Reported alongside the full (scrubbed) `endpoint`, because the two answer
 * different questions and only one of them is answerable in the product analytics UI.
 * An endpoint with a per-user query or id mints a distinct property value per
 * visitor, so repeated failures of the SAME endpoint render as unrelated rows
 * of one each. Keyed on the route they are one row that can be read, alerted
 * on, and compared week to week.
 *
 * Takes the already-scrubbed endpoint, so a credential redacted out of the path
 * stays redacted here; this only ever removes information.
 */
function endpointRoute(safeEndpoint: string): string {
  const path = safeEndpoint.split(/[?#]/)[0];
  return path
    .split("/")
    .map((seg) => (ID_SEGMENT_RE.test(seg) ? ":id" : seg))
    .join("/");
}

// Report a network-level fetch failure to Analytics. Application 5xx responses are
// NOT reported from here — the backend's global exception handler already
// captures them with full server context, and double-reporting just inflates
// quota and creates duplicate issues. We only surface failures that never reach
// the backend at all: true network failures (offline, DNS, TLS, CORS preflight)
// and, via reportGatewayFailure below, an nginx-synthesized 502/503/504.
// Defensive: before product analytics is initialised (early page load) the report waits for
// init (analyticsReady). Never let observability break the API client.
/**
 * Errors the API client's own fetch rejected with (a network failure or a body
 * that never arrived) — marked where they happen, so a catch site knows one by
 * where it came from, never by the browser's words ("Failed to fetch", "Load
 * failed").
 */
const fetchNetworkFailures = new WeakSet<object>();

/** Marks `err` as one the API client's fetch rejected with. */
export function markApiNetworkFailure(err: unknown): void {
  if (typeof err === "object" && err !== null) fetchNetworkFailures.add(err);
}

/** True for an error the API client's fetch rejected with (see `fetchNetworkFailures`). */
export function isApiNetworkFailure(err: unknown): boolean {
  return typeof err === "object" && err !== null && fetchNetworkFailures.has(err);
}

export function reportFetchNetworkFailure(
  endpoint: string,
  method: string,
  err: unknown,
  startedAt: number,
  extra?: Record<string, unknown>,
): void {
  markApiNetworkFailure(err);
  try {
    // Skip self-firing (polling / lifecycle) endpoints entirely — these failures
    // are almost always backgrounded-tab / network-blip noise. Real outages still
    // surface on user-driven requests, which is enough signal.
    if (isBackgroundEndpoint(endpoint)) return;

    // Skip fetches aborted because the page is unloading / navigating away — the
    // browser cancels inflight requests, which reject with a benign network
    // TypeError (same class as the polling skip, but for one-shot requests
    // caught mid-navigation — e.g. GET /api/usage/me racing the login redirect).
    // A genuine outage still surfaces on requests made while the page is stable.
    if (isNavigatingAway) return;

    // Same benign abort, one lifecycle event over: the page was backgrounded
    // while this request was in flight and the browser killed it. Restricted to
    // a network-level TypeError — that is the only shape a browser-initiated
    // abort takes. A gateway 5xx (reportGatewayFailure, a plain Error) is a real
    // server response and still reports from a hidden tab.
    if (err instanceof TypeError && pageWasHiddenSince(startedAt)) return;

    // The device itself had no network, so the request never left the phone and
    // says nothing about our backend. `navigator.onLine` is only trustworthy in
    // the negative — false means the OS reports no connectivity — and that is
    // the only direction read here. A mobile radio handoff drops it for a second
    // or two mid-request and the page works either side of the gap: a request
    // that falls in the hole fails both attempts within a second, and a retry
    // moments later reaches the backend. Every such report is a product analytics issue
    // that reads like an outage and has no fix. Same shape as the guards above: `page_hidden`
    // and `user_offline` are the two benign classes, so they get the same
    // treatment rather than a flag nobody can act on. Restricted to a network
    // TypeError — a gateway 5xx is a real server response and still reports,
    // since `onLine` can flip after the answer lands.
    // Span-aware, like `pageWasHiddenSince` above: "was the device offline at
    // any point while this request was in flight", not "is it offline now".
    // Reading `onLine` only at report time missed every drop that recovered
    // before the report fired — which is most of them, since the retry puts a
    // second or more between the failure and the capture.
    if (err instanceof TypeError && deviceWasOfflineSince(startedAt)) {
      return;
    }

    const ph = analytics as unknown as {
      __loaded?: boolean;
      captureException?: (err: Error, props?: Record<string, unknown>) => void;
      capture?: (event: string, props?: Record<string, unknown>) => void;
    };

    const nav = typeof navigator !== "undefined" ? navigator : undefined;
    const connection = (
      nav as
        | (Navigator & {
            connection?: {
              effectiveType?: string;
              downlink?: number;
              rtt?: number;
            };
          })
        | undefined
    )?.connection;
    const doc = typeof document !== "undefined" ? document : undefined;
    const win = typeof window !== "undefined" ? window : undefined;
    const online = nav?.onLine;
    const visibility = doc?.visibilityState;
    const errorMessage =
      err instanceof Error
        ? err.message
        : typeof err === "string"
          ? err
          : undefined;

    // Classify likely cause. Flags on the event, not filters: the two benign
    // classes (backgrounded tab, offline device) are already dropped above for a
    // network TypeError, so what these mark is the residue — a gateway 5xx that
    // arrived while the flags happened to be set. Kept because a real server
    // answer is an outage signal whatever the connectivity flags say.
    const userOffline = online === false;
    const pageHidden = visibility === "hidden";

    // Guest-report endpoints and result pages carry the order's capability
    // token in the path (and a payment session id in the query) — redact before
    // anything reaches analytics.
    const safeEndpoint = scrubSensitiveUrl(endpoint);

    const props = {
      source: "frontend",
      error_origin: "fetch_network",
      endpoint: safeEndpoint,
      // Groupable form of the above — see endpointRoute.
      endpoint_route: endpointRoute(safeEndpoint),
      method,
      duration_ms: Math.round(performance.now() - startedAt),
      online,
      connection_type: connection?.effectiveType,
      connection_downlink: connection?.downlink,
      connection_rtt: connection?.rtt,
      visibility_state: visibility,
      page_url: win ? scrubSensitiveUrl(win.location.pathname) : undefined,
      page_search: win ? scrubSensitiveUrl(win.location.search) : undefined,
      error_name: err instanceof Error ? err.name : undefined,
      error_message: errorMessage,
      user_offline: userOffline,
      page_hidden: pageHidden,
      // Single categorical field for quick dashboard grouping.
      failure_category: userOffline
        ? "user_offline"
        : pageHidden
          ? "page_hidden"
          : "other",
      // Callers that reuse this reporter for a different failure shape override
      // `error_origin` (and add e.g. `http_status`) through here.
      ...extra,
    };
    const send = () => {
      if (!ph.__loaded) return;
      if (err instanceof Error) {
        ph.captureException?.(err, props);
      } else {
        ph.capture?.("$exception", {
          $exception_type: "FetchError",
          $exception_message:
            typeof err === "string" ? err : `Fetch failed on ${safeEndpoint}`,
          $exception_source: "frontend",
          ...props,
        });
      }
    };
    // A page's first request can fail before analytics.init (deferred to idle):
    // held for init instead of dropped (declined consent: the SDK's opt-out drops it).
    if (ph.__loaded) send();
    else whenAnalyticsReady(send);
  } catch {
    // never throw from the reporter
  }
}

// A gateway 5xx is the one server error NOBODY reports: 502/503/504 are
// synthesized by nginx when the backend is unreachable or exceeded
// proxy_read_timeout, so the request never reaches FastAPI and its global
// exception handler captures nothing. Client-side it isn't a network TypeError
// either, so reportFetchNetworkFailure never ran and reportClientError skips
// every ApiError — a backend outage was completely invisible.
//
// Call this ONLY after the one automatic retry has already failed, or on a
// request that never retries a 5xx (a write, or a metered GET that opted out) —
// where the user really did see the failure. A routine deploy container swap
// heals on the retry and stays silent. 500 is deliberately NOT reported — that
// one really does reach the backend, which already captured it with server
// context.
export function reportGatewayFailure(
  endpoint: string,
  method: string,
  status: number,
  startedAt: number,
): void {
  // Reuses the network reporter's guards (background/polling endpoints, page
  // unloading, product analytics not initialised) and its connectivity context.
  reportFetchNetworkFailure(
    endpoint,
    method,
    // Scrubbed at construction: this message ships to product analytics verbatim as the
    // exception message, and guest-report endpoints embed a capability token.
    new Error(`${method} ${scrubSensitiveUrl(endpoint)} → ${status} (gateway)`),
    startedAt,
    { error_origin: "gateway_5xx", http_status: status },
  );
}
