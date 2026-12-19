/**
 * `signup_form_rejected` — why a press of the sign-up button on
 * RegisterForm created no account. Browser-only: never
 * compared with the server `signup_submitted`. Carries field names, failed
 * rule keys and codes only — never the email, the password or any part of them.
 */
import analytics from "@/lib/analytics";
import { z } from "zod";

import { ApiError } from "@/services/api";
import { PASSWORD_REQUIREMENTS, isBlockedEmailDomain } from "@/lib/validations/auth";

export const SIGNUP_FORM_REJECTED = "signup_form_rejected";

type EmailReason = "format" | "blocked_domain" | "empty" | null;

function emailReason(invalid: boolean, email: string): EmailReason {
  if (!invalid) return null;
  if (!email) return "empty";
  if (!z.string().email().safeParse(email).success) return "format";
  return isBlockedEmailDomain(email) ? "blocked_domain" : "format";
}

/** Client validation refused the submit (react-hook-form's onInvalid). */
export function trackSignupClientRejected(
  invalidFields: string[],
  values: { email?: string; password?: string },
  xSuspended: boolean,
): void {
  try {
    const password = values.password ?? "";
    analytics.capture(SIGNUP_FORM_REJECTED, {
      stage: "client",
      fields: [...invalidFields].sort(),
      password_failed: PASSWORD_REQUIREMENTS.filter((r) => !r.test(password)).map((r) => r.key),
      email_reason: emailReason(invalidFields.includes("email"), values.email ?? ""),
      x_suspended: xSuspended,
    });
  } catch {
    // Tracking must never break the form.
  }
}

/** The server refused the register call. No detail text: it may echo the email. */
export function trackSignupServerRejected(err: unknown, xSuspended: boolean): void {
  try {
    const code = err instanceof ApiError ? err.detailData?.code : undefined;
    analytics.capture(SIGNUP_FORM_REJECTED, {
      stage: "server",
      status: err instanceof ApiError ? err.status : null,
      code: typeof code === "string" ? code : null,
      x_suspended: xSuspended,
    });
  } catch {
    // Tracking must never break the form.
  }
}
