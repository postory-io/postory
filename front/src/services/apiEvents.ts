/**
 * The three app-wide pub/sub buses `apiRequest` fires on a structured error
 * response — plan limit / feature lock, X OAuth reauth, social-account conflict
 * — with the guards that recognise each payload; and the credits-spent window
 * event `apiRequest` fires on a 429 credit_limit (re-exported from `usage`).
 *
 * Moved out of `api.ts` unchanged; consumers keep importing from
 * `@/services/api`, which re-exports every name here. Each bus's handler
 * slot is module state that exists once, in this module. Must never import
 * `./api`: `api.ts` imports this module.
 */
import { ApiError } from "./apiError";

/**
 * Structured detail body the backend returns when a plan limit is hit (HTTP 429)
 * or a feature is locked (HTTP 403). These are the ONLY 429/403 responses that
 * carry a `detail.code` string — ordinary 403s (banned/suspended) carry
 * `detail` as a plain string or `{type, reason}` WITHOUT a `code`. We gate
 * strictly on `code` being one of the values in `LIMIT_ERROR_CODES`.
 */
export interface LimitErrorDetail {
  code: LimitErrorCode;
  metric?: string;
  current?: number;
  limit?: number;
  plan?: string;
  reset_at?: string | null;
  /** English prose for display; never matched — branch on `reason`. */
  upgrade_message?: string;
  /**
   * The structured case behind the wall, when the backend names one:
   * `"out_of_credits"` is check_credit_limit's plain out-of-credits wall, whose
   * copy the client translates; `"chat"` is a message below its base price,
   * `"post_assistant"` a Format or assistant call below its price and `"ai_image"` is the AI image dialog's shortfall,
   * each worded from `balance` and `cost`; `"publish"` is the publish/schedule wall,
   * worded from `balance`, `cost` and `deliveries`. Absent from every other writer
   * (and from a backend older than the field — its English message is then shown as sent).
   */
  reason?: string;
  /** With `reason: "publish"`: the deliveries (one per account) the wall priced. */
  deliveries?: number;
  /** With `reason: "publish"`: true when the deliveries were being scheduled — charged when they go out, not now. */
  scheduled?: boolean;
  /**
   * An affordability refusal (`CreditShortfall` in the backend): the credits the
   * user has and the credits this action needs. `current`/`limit` mean something
   * different per writer, so when these are present they are what a renderer
   * shows (`components/billing/creditShortfall.ts`).
   */
  balance?: number;
  cost?: number;
  /** With `plan_limit`: the slug of the smallest plan that has it; null when no plan has more. */
  upgrade_to?: string | null;
  /** FE-only: this app wrote `upgrade_message` itself, in the reader's language (the server's is English only). */
  localized?: boolean;
  /** FE-only override for the dialog title (e.g. "Upgrade to unlock"). */
  title?: string;
  /** FE-only: bullet list of what the user gains after upgrading. */
  benefits?: string[];
  [key: string]: unknown;
}

export type LimitErrorCode =
  // Chat + post-assistant both draw from the single credit pool.
  | "credit_limit"
  | "social_account_limit"
  // F26: BE raises a structured 429 with this code when a plan-cap-suspended
  // connection is used; include it so the upgrade dialog fires (not a raw error).
  | "connection_suspended"
  // 403 from `require_write_access`: the account has lapsed into read-only mode.
  // Not a metric limit — the global handler opens the "pick a plan" lock dialog.
  | "subscription_required"
  // NB: there is no audit-specific limit code. Profile Audits are metered in
  // credits, so running out arrives as `credit_limit`; losing ACCESS to one is
  // `feature_locked`.
  | "scheduled_posts_limit"
  | "publishing_limit"
  // Video upload exceeds the plan's size cap (free 100 MB / paid 1 GB). Raised
  // as a structured 429 by the backend backstop and fired client-side by the
  // composer pre-check so the global upgrade dialog shows for free users.
  | "video_size_limit"
  // Rolling 24h upload-byte allowance (20x the plan's per-video cap: free
  // 2000 MB, paid 20 GB). Structured 429 from the presign route.
  | "upload_bytes_daily_limit"
  // The media library has no room for the file (metric `library_bytes`,
  // current/limit in bytes). 429 from the library's upload, save and confirm
  // routes (`plan_limits/storage.py`).
  | "media_library_full"
  // 429: past what the free trial includes. `metric` says of what: x_posts, images,
  // image_price, videos or video_price (`plan_limits/shortfall.py`, TrialLimit).
  | "trial_limit"
  // 429: the account's plan lacks the feature, or has no more of it. `metric` says of what,
  // `upgrade_to` the plan that has it (`plan_limits/shortfall.py`, PlanLimit).
  | "plan_limit"
  | "feature_locked";

/**
 * The exact set of `detail.code` values that should trigger the global
 * limit-reached / feature-locked dialog. Anything else is left to the
 * caller's own error handling.
 */
const LIMIT_ERROR_CODES: ReadonlySet<string> = new Set<LimitErrorCode>([
  "credit_limit",
  "social_account_limit",
  // F26: suspended-by-plan-cap connection use also returns a structured 429.
  "connection_suspended",
  "subscription_required",
  "scheduled_posts_limit",
  "publishing_limit",
  "video_size_limit",
  "upload_bytes_daily_limit",
  "media_library_full",
  "trial_limit",
  "plan_limit",
  "feature_locked",
]);

/**
 * Type guard: is this parsed `detail` object a structured plan-limit /
 * feature-locked payload we recognize? Used both internally (to decide whether
 * to fire the global handler) and by consumers that want to special-case these.
 */
export function isLimitErrorDetail(d: unknown): d is LimitErrorDetail {
  return (
    typeof d === "object" &&
    d !== null &&
    "code" in d &&
    typeof (d as { code: unknown }).code === "string" &&
    LIMIT_ERROR_CODES.has((d as { code: string }).code)
  );
}

/**
 * Convenience guard for catch blocks: was this thrown error a structured plan
 * limit / feature-locked error? When true, the global limit handler has already
 * shown the upgrade dialog, so callers should SUPPRESS their own raw error toast
 * (otherwise the user sees both the nice dialog AND a raw `METHOD url → 429: {…}`
 * dump). Returns false for anything else so ordinary errors still surface.
 */
export function isLimitError(err: unknown): boolean {
  return err instanceof ApiError && isLimitErrorDetail(err.detailData);
}

// Tiny global pub/sub for limit errors. A single subscriber (mounted once via
// BillingLimitProvider) captures the latest limit detail and shows the dialog.
// This lets ANY 429/403 limit error from the shared apiRequest wrapper surface
// the upgrade dialog with NO per-call-site wiring. The ApiError is still thrown
// as before, so each caller's own error handling is unaffected.
let limitHandler: ((detail: LimitErrorDetail) => void) | null = null;

/**
 * Register the (single) handler invoked when a structured limit error occurs.
 * Returns nothing; pass `null` (or call again with a new fn) to replace it. The
 * provider clears it on unmount by passing `null`.
 */
export function setLimitErrorHandler(
  fn: ((detail: LimitErrorDetail) => void) | null,
): void {
  limitHandler = fn;
}

/**
 * Notify the registered limit handler. Defensive: never let a throwing handler
 * break the API client / swallow the original ApiError.
 *
 * Exported so FE-side feature gates (e.g. the content calendar read-only mode)
 * can open the shared upgrade dialog programmatically with a synthetic
 * `feature_locked` detail, BEFORE issuing a request.
 */
export function notifyLimitError(detail: LimitErrorDetail): void {
  if (!limitHandler) return;
  try {
    limitHandler(detail);
  } catch {
    // never throw from the notifier
  }
}

// ── Credits spent / balance possibly changed ────────────────────────
// A window event, not a single-handler slot: `CalendarGateProvider` refetches
// usage on it so the sidebar balance moves without a reload. Re-exported from
// `services/usage`. Nothing listens outside the app shell, so firing it is
// always safe.
export const CREDITS_SPENT_EVENT = "postory:credits-spent";

export function notifyCreditsSpent(): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new Event(CREDITS_SPENT_EVENT));
}

/**
 * A 429 `credit_limit` means the client offered a spend on a balance the server
 * no longer has (spent over MCP, in another tab, or by a hold) — whoever asked,
 * and whether or not the dialog was suppressed, the shown balance is stale.
 */
export function isCreditLimitRefusal(status: number, d: unknown): boolean {
  return status === 429 && isLimitErrorDetail(d) && d.code === "credit_limit";
}

// ── X OAuth 1.0a → 2.0 forced reconnect ─────────────────────────────
// A legacy (OAuth 1.0a) X connection is blocked from every API-usage action
// until the user reconnects via OAuth 2.0. The backend returns 409 with
// `detail.code === "x_reauth_required"`; this mirrors the limit pub/sub so ANY
// such action (post, schedule, audit, retry) surfaces the reconnect modal with
// no per-call-site wiring.
export const X_REAUTH_CODE = "x_reauth_required";

export function isXReauthDetail(d: unknown): boolean {
  return (
    typeof d === "object" &&
    d !== null &&
    "code" in d &&
    (d as { code: unknown }).code === X_REAUTH_CODE
  );
}

/** Catch-block guard: was this a 409 X-reauth error? When true the global modal
 * already opened, so callers should suppress their own raw error toast. */
export function isXReauthError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 409 && isXReauthDetail(err.detailData);
}

let xReauthHandler: (() => void) | null = null;

/** Register the single handler (mounted via XReauthProvider). */
export function setXReauthHandler(fn: (() => void) | null): void {
  xReauthHandler = fn;
}

/** Notify the registered handler. Defensive: never throw from the notifier. */
export function notifyXReauth(): void {
  if (!xReauthHandler) return;
  try {
    xReauthHandler();
  } catch {
    // never throw from the notifier
  }
}

// ── Provider account already owned by another Postory user ────────────
export const SOCIAL_ACCOUNT_CONFLICT_CODE = "social_account_already_connected";

/** How the owning Postory account signs in (backend `sign_in_hint`):
 * `x_same` signs in with the very X account just proved (connect path only),
 * `x` with a different X account. */
export interface SignInHint {
  method: "google" | "email" | "x" | "x_same";
  /** `v•••@gmail.com`, or null when the owner has no usable address. */
  email_masked: string | null;
}

export interface SocialAccountConflictDetail {
  code: typeof SOCIAL_ACCOUNT_CONFLICT_CODE;
  platform?: string;
  message?: string;
  /** Present when the owner is known (the caller just proved control via OAuth). */
  owner_hint?: SignInHint | null;
  /** Why, when it is not a channel connected elsewhere now (an edition's own case). */
  reason?: string;
}

export function isSocialAccountConflictDetail(
  detail: unknown,
): detail is SocialAccountConflictDetail {
  return (
    typeof detail === "object" &&
    detail !== null &&
    "code" in detail &&
    (detail as { code: unknown }).code === SOCIAL_ACCOUNT_CONFLICT_CODE
  );
}

export function isSocialAccountConflictError(err: unknown): boolean {
  return (
    err instanceof ApiError &&
    err.status === 409 &&
    isSocialAccountConflictDetail(err.detailData)
  );
}

let socialAccountConflictHandler:
  | ((detail: SocialAccountConflictDetail) => void)
  | null = null;
let pendingSocialAccountConflict: SocialAccountConflictDetail | null = null;

export function setSocialAccountConflictHandler(
  handler: ((detail: SocialAccountConflictDetail) => void) | null,
): void {
  socialAccountConflictHandler = handler;
  if (handler && pendingSocialAccountConflict) {
    const pending = pendingSocialAccountConflict;
    pendingSocialAccountConflict = null;
    try {
      handler(pending);
    } catch {
      // never throw while registering the provider
    }
  }
}

export function notifySocialAccountConflict(
  detail: SocialAccountConflictDetail,
): void {
  if (!socialAccountConflictHandler) {
    pendingSocialAccountConflict = detail;
    return;
  }
  try {
    socialAccountConflictHandler(detail);
  } catch {
    // never throw from the notifier
  }
}

// ── A request's bearer token refused (401) ────────────────────────────
/** What a refused request carried: its token, and which request it was. */
export interface SessionRefusal {
  token: string;
  method: string;
  endpoint: string;
}

/**
 * A credentials 401: the server refused the token itself — expired (30 days),
 * revoked, or its user gone. It carries no code: a 401 with one is a live
 * session's (`email_not_verified`, a network that wants a reconnect:
 * `discord_bot_removed`), which the page already handles.
 */
export function isSessionRefusal(err: unknown): boolean {
  return err instanceof ApiError && err.status === 401 && !err.code;
}

let sessionRefusedHandler: ((refusal: SessionRefusal) => void) | null = null;

/** Register the single handler (AuthProvider: it re-checks the session). */
export function setSessionRefusedHandler(fn: ((refusal: SessionRefusal) => void) | null): void {
  sessionRefusedHandler = fn;
}

/** Notify the registered handler. Defensive: never throw from the notifier. */
export function notifySessionRefused(refusal: SessionRefusal): void {
  if (!sessionRefusedHandler) return;
  try {
    sessionRefusedHandler(refusal);
  } catch {
    // never throw from the notifier
  }
}
