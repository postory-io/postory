/**
 * "This X account is connected to another Postory account".
 *
 * X sign-in refuses an X account that is only another user's connection with
 * `x_connected_elsewhere` and a hint of how that account signs in. The X
 * callback page carries the hint to `/login` in the query; the login page reads
 * it back through `readSignInHint`, which accepts only the shape the backend
 * writes (`sign_in_hint` in back/app/services/social_account_ownership.py), so
 * a crafted link cannot put arbitrary text on the sign-in page.
 */
import type { SignInHint } from "@/services/api";

export const X_CONNECTED_ELSEWHERE = "x_connected_elsewhere";

const METHODS: ReadonlySet<string> = new Set(["google", "email", "x", "x_same"]);
// `v•••@gmail.com`: one character, the bullets, a plain domain.
const MASKED_EMAIL = /^[^\s@]•••@[A-Za-z0-9.-]{1,80}$/;

/** A hint from an API detail or the query, or null when it is not one. */
export function parseSignInHint(raw: unknown): SignInHint | null {
  if (typeof raw !== "object" || raw === null) return null;
  const { method, email_masked } = raw as Record<string, unknown>;
  if (typeof method !== "string" || !METHODS.has(method)) return null;
  const masked =
    typeof email_masked === "string" && MASKED_EMAIL.test(email_masked)
      ? email_masked
      : null;
  return { method: method as SignInHint["method"], email_masked: masked };
}

/** Where the X callback sends a refused sign-in. */
export function connectedElsewhereLoginPath(
  hint: SignInHint | null,
  addAccount = false,
): string {
  const query = new URLSearchParams({ error: X_CONNECTED_ELSEWHERE });
  if (hint) {
    query.set("method", hint.method);
    if (hint.email_masked) query.set("hint", hint.email_masked);
  }
  if (addAccount) query.set("addAccount", "1");
  return `/login?${query.toString()}`;
}

/** The refusal on `/login`: `{ hint }` (hint null when absent), else null. */
export function readConnectedElsewhere(
  params: URLSearchParams | { get(name: string): string | null },
): { hint: SignInHint | null } | null {
  if (params.get("error") !== X_CONNECTED_ELSEWHERE) return null;
  return {
    hint: parseSignInHint({
      method: params.get("method"),
      email_masked: params.get("hint"),
    }),
  };
}
