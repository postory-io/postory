import { captureWhenReady } from "@/lib/analyticsReady";
import { ApiError } from "@/services/api";

/**
 * Sign-in and verification refusals a person meets only as a line on the form —
 * reported as a status and the server's code, never the email or the words.
 */
function refusalFacts(error: unknown): { status: number | null; code: string | null } {
  if (error instanceof ApiError) return { status: error.status, code: error.code };
  if (error instanceof TypeError) return { status: null, code: "network" };
  return { status: null, code: error instanceof Error ? error.name : null };
}

/** The email-and-password form refused a sign-in. */
export function captureLoginRejected(error: unknown): void {
  captureWhenReady("login_form_rejected", refusalFacts(error));
}

/** Where a "send the link again" was pressed. */
export type ResendSurface = "register" | "login" | "verify_email" | "ai_apps_connect";

/** "Send the confirmation link again" failed. */
export function captureVerificationResendFailed(error: unknown, surface: ResendSurface): void {
  captureWhenReady("verification_resend_failed", { ...refusalFacts(error), surface });
}
