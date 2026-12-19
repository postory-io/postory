"use client";

import analytics from "@/lib/analytics";
import type { IntlShape } from "react-intl";

import { extractLimitDetail } from "@/lib/limitErrors";
export { extractLimitDetail } from "@/lib/limitErrors";

import { ApiError, clearAuthToken, type LimitErrorDetail } from "@/services/api";
import { isEmailNotVerified } from "@/services/apiError";
import { getSession } from "@/services/sessions";
import type { SessionDetail } from "@/types/session";
import type { StudioSurface } from "@/types/studio";

/** Where a session of each surface is canonically viewed. A legacy Account
 *  Assistant chat (that product left Postory) has no page here. */
export const SURFACE_BASE_PATH: Partial<Record<StudioSurface, string>> = {
  posts: "/studio",
};

// A stale/expired/invalid auth token surfaces as a 401 ("Could not validate
// credentials") on the session endpoints. This is expected auth churn, not an
// app error — we must NOT console.error it (ErrorReporter would forward it to
// Product analytics Error Tracking as a false exception, and api.ts already excludes 4xx
// from reporting by design). Instead clear the dead token and send the user to
// /login via a HARD navigation: a soft router redirect would bounce off the
// auth layout's "already authenticated → /app" guard while the in-memory user
// is still stale. Guarded so concurrent 401s (initial load + an in-flight poll)
// don't double-fire the redirect.
let redirectingToLogin = false;

export function handleSessionAuthExpired(): void {
  if (redirectingToLogin) return;
  redirectingToLogin = true;
  clearAuthToken();
  if (typeof window !== "undefined") {
    // replace: an automatic auth redirect never leaves a Back target behind.
    window.location.replace("/login");
  }
}

/**
 * A 401 on a session endpoint, answered by what it is: `email_not_verified`
 * (get_current_active_user) is a signed-in user who has not verified yet — keep
 * the token and send them to /app, whose attention strip holds the verify row.
 * Hard navigation, so /app reads the account afresh rather than a stale
 * in-memory "verified". Any other 401 is an expired login → /login.
 */
let redirectingToVerify = false;

export function handleSessionUnauthorized(err: ApiError): void {
  if (!isEmailNotVerified(err)) {
    handleSessionAuthExpired();
    return;
  }
  if (redirectingToVerify) return;
  redirectingToVerify = true;
  if (typeof window !== "undefined") window.location.replace("/app");
}

/** Test-only: forget a redirect already fired, so each case starts clean. */
export function resetSessionRedirectsForTest(): void {
  redirectingToLogin = false;
  redirectingToVerify = false;
}

/** The session, or null when it is gone (404) or refused (401: an expired login → /login, an unverified email → /app). */
export async function loadSession(sessionId: string): Promise<SessionDetail | null> {
  if (!sessionId) return null;
  try {
    return await getSession(sessionId);
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) {
      return null;
    }
    // Expired/invalid token → graceful logout + redirect to /login; an
    // unverified email → /app's verify row, still signed in. Returning null
    // (instead of throwing + console.error) keeps this off product analytics Error
    // Tracking, since it's expected auth churn rather than an app failure.
    if (err instanceof ApiError && err.status === 401) {
      handleSessionUnauthorized(err);
      return null;
    }
    console.error("Failed to fetch session:", err);
    throw err;
  }
}

/**
 * Classify a refused or failed send and record it (`chat_send_failed`): a plan
 * limit (shown as the in-chat upgrade notice), a 409 conflict, or an error.
 */
export function reportSendFailure(
  err: unknown,
  meta: { sessionId: string; isInitial: boolean; messageLength: number; surface: StudioSurface },
): { limitDetail: LimitErrorDetail | null; isConflict: boolean } {
  const limitDetail = extractLimitDetail(err);
  const httpStatus = httpStatusOf(err);
  const isConflict = httpStatus === 409;
  analytics.capture("chat_send_failed", {
    session_id: meta.sessionId,
    is_initial_message: meta.isInitial,
    http_status: httpStatus,
    failure_kind: limitDetail ? "plan_limit" : isConflict ? "concurrent_limit_hit" : "send_error",
    limit_code: limitDetail?.code ?? null,
    error_code: err instanceof ApiError ? err.code : null,
    error_message: errorMessageOf(err),
    message_length: meta.messageLength,
    surface: meta.surface,
  });
  return { limitDetail, isConflict };
}

export function errorMessageOf(err: unknown): string {
  return (err instanceof Error ? err.message : String(err)).slice(0, 500);
}

export function httpStatusOf(err: unknown): number | undefined {
  return err instanceof ApiError ? err.status : undefined;
}

/**
 * Report a polling failure to BOTH the funnel event and Error Tracking, with the
 * endpoint/status context attached — otherwise the product analytics Issue reads only
 * "An error occurred". Deliberately not console.error: ErrorReporter would re-fire a
 * duplicate $exception without these fields.
 */
export function reportPollingError(
  err: unknown,
  meta: { sessionId: string; taskId: string; elapsedMs: number },
): void {
  const isApi = err instanceof ApiError;
  const errorName = err instanceof Error ? err.name : typeof err;
  const errorMessage = errorMessageOf(err);
  const nav = typeof navigator !== "undefined" ? navigator : undefined;
  const connection = (
    nav as (Navigator & { connection?: { effectiveType?: string } }) | undefined
  )?.connection;

  const context = {
    source: "frontend",
    error_origin: "task_polling",
    session_id: meta.sessionId,
    task_id: meta.taskId,
    endpoint: isApi ? err.endpoint : undefined,
    method: isApi ? err.method : undefined,
    http_status: isApi ? err.status : undefined,
    error_name: errorName,
    error_message: errorMessage,
    error_detail: (isApi ? err.detail : undefined)?.slice(0, 500),
    elapsed_ms: meta.elapsedMs,
    online: nav?.onLine,
    connection_type: connection?.effectiveType,
    visibility_state: typeof document !== "undefined" ? document.visibilityState : undefined,
    page_url: typeof window !== "undefined" ? window.location.pathname : undefined,
  };

  analytics.capture("chat_task_polling_error", context);

  if (err instanceof Error) {
    analytics.captureException(err, context);
  } else {
    analytics.capture("$exception", {
      $exception_type: errorName,
      $exception_message: errorMessage,
      $exception_source: "frontend",
      ...context,
    });
  }
}


/** What a failed turn says: the server's own line (English only) to English readers, else our generic one. */
export function turnFailureLine(error: string | null | undefined, intl: Pick<IntlShape, "locale" | "formatMessage">): string {
  return (intl.locale.startsWith("en") && error)
    || intl.formatMessage({ id: "chat.error.turn_failed", defaultMessage: "Something went wrong. Please try again." });
}

/**
 * Append an in-transcript error bubble, keeping the rest of the session as-is.
 * Returns `null`/the previous value untouched when there is no session to append to,
 * so it can be used directly inside a `setSession` updater.
 */
export function appendErrorMessage<
  T extends { messages: { type: string; content: string; timestamp: string }[] },
>(session: T | null, content: string): T | null {
  if (!session) return session;
  return {
    ...session,
    messages: [
      ...session.messages,
      {
        type: "error" as const,
        content,
        timestamp: new Date().toISOString(),
      },
    ],
  };
}
