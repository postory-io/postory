/**
 * API client with fetch wrapper, base URL configuration, and error handling
 *
 * Split along three seams, all re-exported below so every consumer (and every
 * `vi.mock("@/services/api", …)`) keeps importing from this path:
 *  - `apiRetry.ts`  — retry constants + Analytics-noise classification/reporting
 *  - `apiEvents.ts` — the limit / X-reauth / account-conflict pub/sub buses
 *  - `apiError.ts`  — `ApiError`, `errorBody`, `extractErrorDetail`
 */
import { getApiBase } from "@/lib/apiBase";
import { attributionHeader } from "@/lib/firstTouch";
import { learnYouTubeData } from "@/lib/analyticsYouTubeData";
import { safeLocalStorage } from "@/lib/safeStorage";

import { ApiError, extractErrorDetail } from "./apiError";
import {
  isCreditLimitRefusal,
  isLimitErrorDetail,
  isSocialAccountConflictDetail,
  isXReauthDetail,
  isSessionRefusal,
  notifyCreditsSpent,
  notifyLimitError,
  notifySessionRefused,
  notifySocialAccountConflict,
  notifyXReauth,
} from "./apiEvents";
import {
  NETWORK_RETRY_DELAYS_MS,
  SSR_FETCH_TIMEOUT_MS,
  TRANSIENT_UPSTREAM_STATUSES,
  isAbortError,
  isNavigatingAwayNow,
  reportFetchNetworkFailure,
  reportGatewayFailure,
} from "./apiRetry";

export { ApiError, errorBody } from "./apiError";
export {
  SOCIAL_ACCOUNT_CONFLICT_CODE,
  X_REAUTH_CODE,
  isLimitError,
  isLimitErrorDetail,
  isSocialAccountConflictDetail,
  isSocialAccountConflictError,
  isXReauthDetail,
  isSessionRefusal,
  isXReauthError,
  notifyLimitError,
  notifySocialAccountConflict,
  notifyXReauth,
  setLimitErrorHandler,
  setSessionRefusedHandler,
  setSocialAccountConflictHandler,
  setXReauthHandler,
} from "./apiEvents";
export type {
  LimitErrorCode,
  LimitErrorDetail,
  SignInHint,
  SocialAccountConflictDetail,
} from "./apiEvents";
export { isAbortError, isApiNetworkFailure, markApiNetworkFailure, markFullPageNavigation } from "./apiRetry";

const AUTH_TOKEN_KEY = "auth_token";

// One-time purge of the legacy non-httpOnly `auth_token` cookie. Nothing reads
// it (there is no middleware.ts and the backend is Bearer-header only), but
// next.config.ts rewrites /ingest/* to product analytics and Next's proxy forwards every
// inbound header — Cookie included — so the 30-day JWT was shipped to product analytics on
// every pageview, autocapture event and recorder asset fetch. This runs at
// MODULE scope, not in a React effect, on purpose: every page imports this
// module, so the cookie is gone before the first request leaves the page, while
// an effect could lose the race with a marketing-page pageview.
if (typeof document !== "undefined") document.cookie = `${AUTH_TOKEN_KEY}=; path=/; max-age=0`;

/**
 * Get the API base URL from environment or default. See `lib/apiBase` — it is
 * shared with the handful of callers that build a URL without `apiRequest`.
 */
const getBaseUrl = getApiBase;

/**
 * Open the creator's TikTok confirmation (`/calendar/tiktok`) the server named:
 * a schedule or publish that went ahead for the other accounts and left
 * TikTok to confirm (`tiktok_preview_url`).
 */
export function openTikTokPreview(url: string | null | undefined): void {
  if (!url || typeof window === "undefined") return;
  const preview = new URL(url, window.location.origin);
  if (preview.pathname !== "/calendar/tiktok") return;
  // The draft is saved by now: the composer's "Leave site?" must not stop this
  // navigation (a Cancel there left TikTok unconfirmed with no hint). A page
  // restored from the bfcache asks again.
  openingTikTokPreview = true;
  window.addEventListener("pageshow", () => { openingTikTokPreview = false; }, { once: true });
  window.location.assign(preview.pathname + preview.search);
}

let openingTikTokPreview = false;

/** Whether the TikTok confirmation is opening: the composer's leave warning stands down. */
export function isOpeningTikTokPreview(): boolean {
  return openingTikTokPreview;
}

/**
 * Get stored auth token from localStorage
 */
export function getAuthToken(): string | null {
  if (typeof window === "undefined") return null;
  return safeLocalStorage.getItem(AUTH_TOKEN_KEY);
}

/**
 * Store auth token in localStorage. Deliberately NOT mirrored into a cookie:
 * nothing reads one, and a cookie rides along on the /ingest/* product analytics proxy.
 */
export function setAuthToken(token: string): void {
  if (typeof window === "undefined") return;
  // In the in-app WebViews / strict privacy modes this wrapper exists for,
  // the write is a no-op: login succeeds, the token is dropped, the next request
  // 401s and the user is bounced back to the login screen forever. Every step
  // after this looks like ordinary business logic (a 401 nobody reports), so
  // this console.error — forwarded to product analytics by ErrorReporter — is the only
  // signal we get. At most one per login attempt, only from broken browsers.
  if (!safeLocalStorage.setItemChecked(AUTH_TOKEN_KEY, token)) {
    console.error("auth token could not be persisted (storage unavailable)");
  }
}

/**
 * Clear auth token from localStorage, and the legacy cookie with it
 */
export function clearAuthToken(): void {
  if (typeof window === "undefined") return;
  safeLocalStorage.removeItem(AUTH_TOKEN_KEY);
  document.cookie = `${AUTH_TOKEN_KEY}=; path=/; max-age=0`;
}

/**
 * Options for API requests
 */
interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  skipAuth?: boolean;
  /**
   * Skip firing the global limit-reached dialog for a structured 429/403 on this
   * one request. Use when the caller renders its own in-context limit UI (e.g.
   * the chat shows an inline "plan limit reached" notice instead of the modal).
   * The ApiError is still thrown as usual.
   */
  suppressLimitHandler?: boolean;
  /**
   * Whether GET/HEAD requests may be replayed once after a network failure or
   * transient gateway 5xx (`TRANSIENT_UPSTREAM_STATUSES`). Disable this for endpoints that are syntactically idempotent
   * but reserve quota, spend credit, or trigger paid provider work.
   */
  retryIdempotent?: boolean;
  /**
   * Retry this request once after a network-level failure or a gateway
   * transient gateway 5xx (`TRANSIENT_UPSTREAM_STATUSES`) even though it isn't a GET/HEAD. Opt-in per call site, and ONLY
   * for writes that are safe to replay — endpoints that create a throwaway
   * payment provider's hosted-page session (checkout / portal / top-up), re-read state
   * (sync / reconcile), or set a terminal flag the server already treats as
   * idempotent (signup welcome done/skip). A replay there costs at most one
   * unused payment session; never set this on something that charges, schedules,
   * or cancels.
   *
   * Why it's needed: iOS Safari hands back a keep-alive socket that died while
   * the app was backgrounded (or across a Wi-Fi↔cellular switch) and the first
   * request on it rejects with `TypeError: Load failed`. On a GET the automatic
   * retry below hides that; on a POST the user just saw "something went wrong"
   * and no redirect, and clicking again after a reload worked.
   *
   * The gateway 5xx half is the same blind spot seen from nginx's side: it will
   * not pass a POST to the next upstream once the request has been written
   * (`proxy_next_upstream` excludes `non_idempotent` by default), so a `back`
   * container swap turns an inflight write into a hard 502 for the user while
   * every GET around it self-heals.
   */
  retryOnNetworkError?: boolean;
  /**
   * Whether a transient gateway 5xx (`TRANSIENT_UPSTREAM_STATUSES`) may be replayed at all (default true). Set false on a
   * metered request that wants the network-level replay from
   * `retryOnNetworkError` but must surface every HTTP answer as-is: FastAPI's
   * own 503s (a "busy" guard) carry a
   * structured body the page renders, and a blind replay hides that state and
   * can charge a second allowance unit.
   */
  retryTransientStatus?: boolean;
  /**
   * Called with the HTTP status of a successful response, before the body is
   * returned — for the few endpoints whose 200 and 201 mean different things
   * (an idempotent create answers 200 when it replays an existing row).
   */
  onStatus?: (status: number) => void;
}

/**
 * Make an API request with automatic auth header and error handling
 */
export async function apiRequest<T>(
  endpoint: string,
  options: RequestOptions = {}
): Promise<T> {
  const {
    body,
    skipAuth = false,
    suppressLimitHandler = false,
    retryIdempotent = true,
    retryOnNetworkError = false,
    retryTransientStatus = true,
    onStatus,
    headers: customHeaders,
    ...fetchOptions
  } = options;

  const headers: HeadersInit = {
    "Content-Type": "application/json",
    ...customHeaders,
  };

  // Add auth header if token exists and not skipping auth
  const sentToken = skipAuth ? null : getAuthToken();
  if (sentToken) {
    (headers as Record<string, string>)["Authorization"] = `Bearer ${sentToken}`;
  }

  const url = `${getBaseUrl()}${endpoint}`;
  const method = (fetchOptions.method ?? "GET").toUpperCase();

  // First touch + product analytics session on every write, for the server-side
  // conversion events (lib/firstTouch). Browser only.
  if (method !== "GET" && method !== "HEAD") {
    const attribution = attributionHeader();
    if (attribution) (headers as Record<string, string>)["X-Attribution"] = attribution;
  }

  // Only GET/HEAD are safe to auto-retry — replaying a write could double-post.
  const isIdempotent = method === "GET" || method === "HEAD";

  let response: Response;
  const startedAt = performance.now();
  // A bare upstream 5xx (502/503/504) is nginx telling us the backend was
  // momentarily unreachable — the couple-second window while the `back`
  // container is swapped during a deploy. It's transient and self-heals, so on
  // an idempotent request — or a write whose call site opted in via
  // `retryOnNetworkError` — we retry once after a short pause instead of
  // throwing. That keeps a routine deploy from surfacing to users as "An error
  // occurred" and spamming product analytics (a poll caught mid-restart used to log one
  // issue). A genuinely-down backend still 5xxs on the retry and throws exactly
  // as before.
  for (let attempt = 0; ; attempt++) {
    try {
      response = await fetch(url, {
        ...fetchOptions,
        headers,
        body: body ? JSON.stringify(body) : undefined,
        // Only when the caller didn't bring its own signal — overriding one
        // would silently break cancellation at that call site.
        signal:
          typeof window === "undefined" && !fetchOptions.signal
            ? AbortSignal.timeout(SSR_FETCH_TIMEOUT_MS)
            : fetchOptions.signal,
      });
    } catch (e) {
      // Our own SSR ceiling fired. Deliberately handled before every branch
      // below: it must not take the never-settling-promise path (that would
      // hang the render forever — the exact failure this ceiling exists to
      // prevent) and must not be retried, since 15s of silence already told us
      // the backend isn't answering and a second attempt only doubles the wait.
      // Not passed to `reportFetchNetworkFailure` — that reports through
      // the analytics library, which is browser-only. Server-side reporting is the call
      // site's `reportServerError` (importing it here would pull the analytics library
      // and its `node:fs` dependency into the client bundle), or
      // `instrumentation.ts`'s `onRequestError` when nothing catches this.
      if (e instanceof DOMException && e.name === "TimeoutError") {
        throw new Error(
          `Request to ${endpoint} timed out after ${SSR_FETCH_TIMEOUT_MS}ms`,
          { cause: e }
        );
      }
      if (isAbortError(e)) {
        return new Promise<T>(() => {}) as never;
      }
      // The same benign abort wearing a different type. A full-document
      // navigation cancels every inflight fetch, and because we pass no
      // AbortSignal the browser reports that as a plain network TypeError
      // rather than an AbortError. Nothing is wrong — but throwing it runs
      // every call site's `catch { console.error("Failed to load X", err) }`,
      // and ErrorReporter forwards console.error to product analytics, so simply
      // leaving a page mid-load created real issues there. Hand back the same
      // never-settling promise the AbortError branch uses: the document is
      // being torn down, so no caller is left waiting on anything. `pageshow`
      // clears the flag, so a bfcache restore reports real failures again.
      if (e instanceof TypeError && isNavigatingAwayNow()) {
        return new Promise<T>(() => {}) as never;
      }
      // A network-level TypeError ("Failed to fetch" / "Load failed") on an
      // idempotent GET/HEAD is almost always transient — a momentary
      // connectivity drop, a connection race at app/component mount (e.g. the
      // reference-data and plans fetches that fire from a useEffect on first
      // paint), an inflight request killed by an SPA route change, or a stale
      // keep-alive socket handed back by iOS Safari after the app was
      // backgrounded. Retry on `NETWORK_RETRY_DELAYS_MS` so a blip self-heals
      // instead of surfacing as a broken UI and spamming Analytics. Two retries,
      // not one: on iOS two attempts 700 ms apart can both die instantly,
      // neither reaching the server while `onLine` stays true, and a reload a
      // few seconds later works — the gap outlasts one short retry. Writes get the
      // same retries only when the call site opted in via `retryOnNetworkError`
      // (replay-safe). The 5xx branch below stays at one: an HTTP answer came
      // back. Unloading pages never get here — they returned above. A genuine
      // outage still fails every retry and is reported + thrown as before.
      if (
        ((isIdempotent && retryIdempotent) || retryOnNetworkError) &&
        attempt < NETWORK_RETRY_DELAYS_MS.length
      ) {
        await new Promise((resolve) => setTimeout(resolve, NETWORK_RETRY_DELAYS_MS[attempt]));
        continue;
      }
      // Network-level failure (offline, DNS, CORS preflight, TLS, fetch aborted
      // for a non-AbortError reason). Surface to product analytics so the user-perceived
      // "white page" / "spinner forever" isn't invisible to us.
      reportFetchNetworkFailure(endpoint, method, e, startedAt);
      throw e;
    }
    if (
      retryTransientStatus &&
      ((isIdempotent && retryIdempotent) || retryOnNetworkError) &&
      attempt === 0 &&
      TRANSIENT_UPSTREAM_STATUSES.has(response.status)
    ) {
      await new Promise((resolve) => setTimeout(resolve, 700));
      continue;
    }
    break;
  }

  // Parse response body (handle 204 No Content)
  let data: unknown;
  try {
    if (response.status === 204 || response.headers.get("content-length") === "0") {
      data = null;
    } else {
      const contentType = response.headers.get("content-type");
      if (contentType?.includes("application/json")) {
        data = await response.json();
        learnYouTubeData(data);
      } else {
        data = await response.text();
      }
    }
  } catch (e) {
    if (isAbortError(e)) {
      return new Promise<T>(() => {}) as never;
    }
    // The response arrived but the body did not — a connection reset
    // partway through a large JSON payload, or a malformed body. It surfaces as
    // the same "Failed to fetch"/"Load failed" TypeError as a connect failure,
    // so reportClientError drops it downstream as "already reported" — which was
    // false for this path, since only the fetch catch above reported. Tagged
    // separately so parse failures stay distinguishable on the dashboard; the
    // reporter's own background-endpoint / unloading guards keep it quiet.
    reportFetchNetworkFailure(endpoint, method, e, startedAt, {
      error_origin: "response_body",
      http_status: response.status,
    });
    throw e;
  }

  // Throw error for non-2xx responses
  if (!response.ok) {
    const rawDetail =
      typeof data === "object" && data !== null && "detail" in data
        ? (data as { detail: unknown }).detail
        : data;
    const detail = extractErrorDetail(rawDetail);
    if (response.status === 409 && typeof data === "object" && data !== null &&
        "code" in data && data.code === "tiktok_consent_required" &&
        "preview_url" in data && typeof data.preview_url === "string") {
      openTikTokPreview(data.preview_url);
    }
    // Plan-limit (429) / feature-locked (403) responses carry a structured
    // `detail` object with a known `code`. Fire the global limit handler BEFORE
    // throwing so the upgrade dialog shows app-wide with no per-call-site
    // wiring. We still throw as usual — callers' own error handling is intact.
    if (
      !suppressLimitHandler &&
      (response.status === 429 || response.status === 403) &&
      isLimitErrorDetail(rawDetail)
    ) {
      notifyLimitError(rawDetail);
    }
    // Every credit refusal re-reads the shared balance, the suppressed ones too:
    // the sidebar showed the page-load balance after a refused
    // slot buy until reload. One place instead of every caller's catch.
    if (isCreditLimitRefusal(response.status, rawDetail)) {
      notifyCreditsSpent();
    }
    // A legacy X connection blocked by the OAuth 2.0 migration gate (409) opens
    // the reconnect modal app-wide, no per-call-site wiring. Still thrown below.
    if (response.status === 409 && isXReauthDetail(rawDetail)) {
      notifyXReauth();
    }
    if (response.status === 409 && isSocialAccountConflictDetail(rawDetail)) {
      notifySocialAccountConflict(rawDetail);
    }
    // 500 is captured by the backend's global exception handler — we don't also
    // report it from here to avoid duplicate issues in Analytics. 4xx is expected
    // business logic (validation/auth) and intentionally not captured. A bare
    // gateway 5xx (TRANSIENT_UPSTREAM_STATUSES) reaches no backend, so it is reported
    // here — and only now, after the retry above already failed.
    // Gated on the body NOT being ours: nginx/Cloudflare synthesize an HTML
    // error page, while a 502/503 our own app raised comes back as JSON
    // `{"detail": ...}`. Those are already logged server-side with real context
    // (payment provider 502, assistant 502, Threads-connect 503) and several are expected
    // business paths ("temporarily at capacity"), so reporting
    // them here would be duplicate noise on a working system.
    if (
      TRANSIENT_UPSTREAM_STATUSES.has(response.status) &&
      !(response.headers.get("content-type") ?? "").includes("application/json")
    ) {
      reportGatewayFailure(endpoint, method, response.status, startedAt);
    }
    const error = new ApiError(response.status, detail, { endpoint, method, body: data });
    // The token this request carried was refused: AuthProvider re-checks the
    // session and, if /auth/me refuses it too, reloads into the boot cascade
    // (next stored account, else sign-in). Without it a tab whose token
    // expired while open kept polling 401s for good.
    if (sentToken && isSessionRefusal(error)) {
      notifySessionRefused({ token: sentToken, method, endpoint });
    }
    throw error;
  }

  onStatus?.(response.status);
  return data as T;
}

/**
 * Make a form-urlencoded request (for OAuth2 login endpoint)
 */
export async function apiFormRequest<T>(
  endpoint: string,
  formData: Record<string, string>
): Promise<T> {
  const url = `${getBaseUrl()}${endpoint}`;

  const body = new URLSearchParams(formData).toString();

  const headers: HeadersInit = {
    "Content-Type": "application/x-www-form-urlencoded",
  };

  // This is the login path and it lives outside apiRequest, so none of the
  // reporting above applied: a network-level failure (offline, DNS/TLS, a broken
  // CORS preflight, iOS Safari's dead keep-alive socket) rejected with a bare
  // TypeError that LoginForm turns into "An unexpected error occurred" with no
  // console.error — nobody was ever told that logins had stopped working.
  // Reporting only: the single-shot behaviour is deliberate (a login is a write).
  const startedAt = performance.now();
  let response: Response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers,
      body,
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    reportFetchNetworkFailure(endpoint, "POST", e, startedAt);
    throw e;
  }

  // Parse response body (handle 204 No Content)
  let data: unknown;
  try {
    if (response.status === 204 || response.headers.get("content-length") === "0") {
      data = null;
    } else {
      const contentType = response.headers.get("content-type");
      if (contentType?.includes("application/json")) {
        data = await response.json();
      } else {
        data = await response.text();
      }
    }
  } catch (e) {
    // Same blind spot one step later: the token arrived but the body didn't.
    reportFetchNetworkFailure(endpoint, "POST", e, startedAt, {
      error_origin: "response_body",
      http_status: response.status,
    });
    throw e;
  }

  // Throw error for non-2xx responses
  if (!response.ok) {
    const rawDetail =
      typeof data === "object" && data !== null && "detail" in data
        ? (data as { detail: unknown }).detail
        : data;
    const detail = extractErrorDetail(rawDetail);
    throw new ApiError(response.status, detail, { endpoint, method: "POST", body: data });
  }

  return data as T;
}
