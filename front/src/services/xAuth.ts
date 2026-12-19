/**
 * "Continue with X" — sign in / sign up through X.
 *
 * Distinct from `services/connectors.ts`, which connects an X account to a
 * session that already exists. These calls run with no session at all
 * (`skipAuth`). The backend binds the round trip to this browser with an
 * HttpOnly state cookie; `credentials: "include"` is required for the e2e
 * cross-origin API as well as harmless on same-origin dev/prod.
 */

import { apiRequest, setAuthToken } from "./api";
import type {
  XAuthUrlResponse,
  XLoginResponse,
} from "@/types/auth";

/** Ask the backend for the X authorization URL, carrying funnel context along. */
export async function getXLoginAuthUrl(params: {
  next?: string | null;
  visitorId?: string | null;
  ref?: string | null;
  /** The page the button sits on — labels the server's attempt `flow`. */
  mode?: "login" | "signup";
  /** `"read"` asks X for read scopes only (flag `x-signin-read-scopes`). */
  scopes?: "read";
}): Promise<XAuthUrlResponse> {
  const query = new URLSearchParams();
  if (params.next) query.set("next", params.next);
  if (params.visitorId) query.set("visitor_id", params.visitorId);
  if (params.ref) query.set("ref", params.ref);
  if (params.mode) query.set("mode", params.mode);
  if (params.scopes) query.set("scopes", params.scopes);
  const qs = query.size ? `?${query.toString()}` : "";
  return apiRequest<XAuthUrlResponse>(`/api/auth/x/auth-url${qs}`, {
    skipAuth: true,
    credentials: "include",
  });
}

/**
 * Complete the OAuth callback. Stores the session token when X gave us enough
 * to create one; returns untouched when an email address is still needed.
 */
export async function completeXLogin(
  code: string,
  state: string,
): Promise<XLoginResponse> {
  const response = await apiRequest<XLoginResponse>("/api/auth/x/callback", {
    method: "POST",
    body: { code, state },
    skipAuth: true,
    credentials: "include",
  });
  if (response.access_token) setAuthToken(response.access_token);
  return response;
}

/** Finish a signup X could not supply an email for. */
export async function completeXSignup(
  ticket: string,
  email: string,
): Promise<XLoginResponse> {
  const response = await apiRequest<XLoginResponse>(
    "/api/auth/x/complete-signup",
    { method: "POST", body: { ticket, email }, skipAuth: true },
  );
  if (response.access_token) setAuthToken(response.access_token);
  return response;
}

/** Move a never-verified typed-address account to another email; the link goes there. */
export async function changeUnverifiedEmail(email: string): Promise<void> {
  await apiRequest("/api/auth/x/unverified-email", { method: "PUT", body: { email } });
}

/** Retire the post-signup wizard after the server confirms a connection.
 *
 * Retried on a transient failure because failing it strands the user: the gate
 * is server-side, so /welcome is the only page they can reach until this call
 * lands. `mark_signup_welcome_done` is deliberately unconditional and guards
 * its analytics on the previous state, so a replay is a no-op. A backend container
 * swap can 502 this POST several times in a row. */
export async function markSignupWelcomeDone(): Promise<void> {
  await apiRequest("/api/auth/welcome-done", {
    method: "POST",
    retryOnNetworkError: true,
  });
}

/** Leave signup onboarding without subscribing — i.e. choose Free.
 *
 * Still named "skip" because that is the endpoint and the analytics event. On the
 * free tier the server resolves a writable user (everyone) to `done`, so this is
 * a finished signup, not an abandoned one. */
export async function skipSignupWelcome(
  stage: "connect" | "processing" | "writing_voice" | "plan",
): Promise<void> {
  await apiRequest("/api/auth/welcome-skip", {
    method: "POST",
    body: { stage },
    // Same trap as markSignupWelcomeDone — the other way out of /welcome, and
    // `skip_signup_welcome` returns early once the state is terminal.
    retryOnNetworkError: true,
  });
}
