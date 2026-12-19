import analytics from "@/lib/analytics";

/**
 * Product analytics flag for the read-only X sign-in: X shows a
 * "Sensitive permissions" box for write scopes and sign-in completion fell.
 * ON asks X for read scopes only; the account is created without a connection
 * and Connect X later asks the write scopes.
 *
 * Opposite default to `oauth-android-chrome-intent`: only an explicit `true`
 * turns it on. Unknown, unloaded, blocked or undefined is OFF — today's flow.
 * Roll out from 0%; to stop it, set the rollout to 0%.
 */
export const X_SIGNIN_READ_SCOPES_FLAG = "x-signin-read-scopes";

export function xSignInReadScopes(): boolean {
  try {
    return analytics.isFeatureEnabled(X_SIGNIN_READ_SCOPES_FLAG) === true;
  } catch {
    return false;
  }
}
