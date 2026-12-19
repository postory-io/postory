import analytics from "@/lib/analytics";

import { stashAddAccountSnapshot } from "@/lib/addAccountRedirect";
import { isAndroid } from "@/lib/oauthLaunch";
import { markFullPageNavigation } from "@/services/api";

/**
 * Google sign-in by full-page redirect: the fallback for browsers that refuse
 * the GIS popup (iOS Safari raises `popup_failed_to_open` when a popup is
 * blocked or the click's user-gesture is gone), and the first choice on
 * Android: there the popup "closes" ~3 s after the click
 * (`popup_closed`, the opener still on /register) and the user lands signed out.
 *
 * The same implicit flow the popup uses (`response_type=token`), so the
 * backend still gets the access token it already accepts at /auth/google. The
 * token returns in the URL fragment of `/auth/google/callback`.
 *
 * Needs `<origin>/auth/google/callback` listed under "Authorized redirect URIs"
 * of the Google OAuth client; without it Google answers redirect_uri_mismatch.
 */
const KEY = "postory_google_redirect";
const TTL_MS = 15 * 60 * 1000;
export const GOOGLE_CALLBACK_PATH = "/auth/google/callback";

/**
 * Product analytics kill switch for the Android redirect. Only an explicit `false` turns
 * it off: unloaded flags (Product analytics blocked, not fetched yet) mean redirect.
 * Runbook — to kill it: rollout 0 % and leave the flag ACTIVE (an inactive
 * flag reads `undefined`, which means ON).
 */
export const GOOGLE_ANDROID_REDIRECT_FLAG = "google-android-redirect";

/** Whether "Continue with Google" skips the popup and redirects: Android, flag not off. */
export function googleRedirectFirst(ua: string): boolean {
  if (!isAndroid(ua)) return false;
  try {
    return analytics.isFeatureEnabled(GOOGLE_ANDROID_REDIRECT_FLAG) !== false;
  } catch {
    return true;
  }
}

export interface GoogleRedirectContext {
  next: string | null;
  /** The sign-up page's `?ref`, gone from the URL by the time Google returns. */
  source: string | null;
}

/**
 * Leave for Google. Stashes the CSRF `state`, the post-login `next` and the page's `source`; the
 * add-account snapshot only in add-account mode, as the popup checks the cap
 * only there (`useAddAccountMode.finalize`).
 */
export function startGoogleRedirect(
  clientId: string,
  next: string | null,
  { addAccount = false, source = null }: { addAccount?: boolean; source?: string | null } = {},
): void {
  const state = crypto.randomUUID();
  try {
    window.sessionStorage.setItem(
      KEY,
      JSON.stringify({ state, next, source, createdAt: Date.now() }),
    );
  } catch {
    // Storage blocked: the callback cannot verify `state` and will refuse the
    // return, so the user sees an error instead of a silent success.
  }
  if (addAccount) stashAddAccountSnapshot();
  const params = new URLSearchParams({
    client_id: clientId,
    redirect_uri: `${window.location.origin}${GOOGLE_CALLBACK_PATH}`,
    response_type: "token",
    scope: "openid email profile",
    include_granted_scopes: "true",
    prompt: "select_account",
    state,
  });
  markFullPageNavigation();
  window.location.assign(
    `https://accounts.google.com/o/oauth2/v2/auth?${params.toString()}`,
  );
}

/** Read and clear the stash. Single-use; stale, missing or malformed reads as null. */
export function consumeGoogleRedirect(): (GoogleRedirectContext & { state: string }) | null {
  try {
    const raw = window.sessionStorage.getItem(KEY);
    window.sessionStorage.removeItem(KEY);
    if (!raw) return null;
    const p = JSON.parse(raw);
    if (
      !p ||
      typeof p.state !== "string" ||
      typeof p.createdAt !== "number" ||
      Date.now() < p.createdAt ||
      Date.now() - p.createdAt > TTL_MS
    ) {
      return null;
    }
    return {
      state: p.state,
      next: typeof p.next === "string" && p.next ? p.next : null,
      source: typeof p.source === "string" && p.source ? p.source : null,
    };
  } catch {
    return null;
  }
}
