import analytics from "@/lib/analytics";

import { detectInAppBrowser } from "@/lib/inAppBrowser";
import { markFullPageNavigation } from "@/services/api";

/**
 * How an OAuth authorize URL is opened, and the `launch` property
 * `oauth_connect_started` carries.
 *
 * Why it exists: on Android the X app holds `handle_all_urls` on x.com and the
 * Threads app on threads.com (their assetlinks.json), so a plain navigation to
 * `x.com/i/oauth2/authorize` is handed to the native app and the browser tab
 * never leaves (`oauth_connect_stalled{navigation_never_left}`). Chromium's
 * external-intent rules treat an `intent://…;package=com.android.chrome;…` URL
 * opened from Chrome as "stay in Chrome", redirects included — documented, but
 * in practice the intent did NOT leave the page: the stall page stayed live,
 * "Continue in Chrome" taps changed nothing, no callback came. Hence the kill
 * switch below, off. Do not turn it on without a real-device check.
 *
 * `form` replaces it for X on Android: a same-tab GET
 * `<form>` submit to the authorize URL, one hidden input per query param.
 * Chromium's `ExternalNavigationHandler.isDirectFormSubmit` keeps a form
 * submission that is not a redirect in the browser, ahead of every app-link
 * rule, and x.com/i/oauth2/authorize answers 200 (no redirect). Verified on an
 * Android 14 emulator (Chrome 113, X Lite signed with X's cert,
 * x.com verified for it): `location.assign` and a link opened the app; the
 * form submit stayed in Chrome on the tap, 1.5 s after it and 16 s after it,
 * and X's login steps (x.com → x.com) stayed too. Its own kill switch:
 * `androidFormLaunchEnabled`. Desktop and iOS never reach it.
 */
export type OAuthLaunch = "form" | "intent_chrome" | "direct";

/**
 * Product analytics switch. Only an explicit `true` turns the intent on — the runbook is
 * on `androidChromeIntentEnabled`.
 */
export const ANDROID_CHROME_INTENT_FLAG = "oauth-android-chrome-intent";

/**
 * Product analytics kill switch for the form launch. Only an explicit `false` turns it
 * off — the runbook is on `androidFormLaunchEnabled`.
 */
export const ANDROID_FORM_LAUNCH_FLAG = "oauth-android-form-launch";

/**
 * Providers whose authorize host an Android app claims (LinkedIn's app claims
 * www.linkedin.com, its authorize page included). Bluesky's authorize
 * page lives on the PDS (bsky.social), which no app claims, so it stays direct —
 * matching the flag's own scope ("X/Threads OAuth").
 */
const APP_CLAIMED_PLATFORMS: ReadonlySet<string> = new Set(["x", "threads", "linkedin"]);

/**
 * Other Chromium browsers put `Chrome/` in their UA too. An intent naming
 * `com.android.chrome` from one of them would move the flow into Chrome, where
 * the user has no Postory session, and the callback would stop at `no_session`.
 */
const NON_CHROME_CHROMIUM =
  /samsungbrowser|edga?\/|opr\/|opera|ucbrowser|yabrowser|miuibrowser|huaweibrowser|vivaldi|duckduckgo|silk|headlesschrome|firefox|fxios/i;

/** Any browser on Android, WebViews included — the one Android test every launch uses. */
export function isAndroid(ua: string): boolean {
  return /android/i.test(ua);
}

/**
 * Chrome itself on Android: not a WebView, not an in-app browser, not another
 * Chromium browser. Brave's UA is Chrome's verbatim, so it is told apart by
 * `navigator.brave`, which only exists there.
 */
export function isAndroidChrome(ua: string): boolean {
  if (!isAndroid(ua) || !/chrome\/\d/i.test(ua)) return false;
  if (NON_CHROME_CHROMIUM.test(ua)) return false;
  // "" referrer: judge the UA alone (the t.co hint is about iOS webviews).
  if (detectInAppBrowser(ua, "") !== null) return false;
  if (typeof navigator !== "undefined" && "brave" in navigator) return false;
  return true;
}

/**
 * Whether the Android Chrome intent may be used — for the launch AND for the
 * stall panel's "Continue in Chrome", so the one flag turns the whole feature
 * off. ON only when the flag is explicitly `true`: the intent was found not
 * to leave the page, so unknown or unloaded
 * (Product analytics blocked, flags not fetched yet) means OFF — a phone that blocks
 * Product analytics must not get the broken "Continue in Chrome".
 *
 * Runbook — it is off: rollout 0 %, and a deactivated or deleted flag reads as
 * `undefined`, which is off too. To turn it on (only after a real-device
 * check), raise `oauth-android-chrome-intent`'s rollout; it then reaches only
 * clients whose flags loaded.
 */
export function androidChromeIntentEnabled(): boolean {
  try {
    return analytics.isFeatureEnabled(ANDROID_CHROME_INTENT_FLAG) === true;
  } catch {
    return false;
  }
}

/**
 * Whether the X form launch may be used on Android. Unknown or unloaded
 * (Product analytics blocked, flags not fetched yet) means ON.
 *
 * Runbook — to kill it: set `oauth-android-form-launch`'s rollout to 0% and
 * leave the flag ACTIVE. Never deactivate or delete it: an inactive flag is not
 * returned to the client, reads as `undefined`, and `undefined` here means ON.
 */
export function androidFormLaunchEnabled(): boolean {
  try {
    return analytics.isFeatureEnabled(ANDROID_FORM_LAUNCH_FLAG) !== false;
  } catch {
    return true;
  }
}

/**
 * Whether a launch of `platform` from this browser is the form submit: X, on
 * Android (any browser — at worst it behaves like today's navigation), while
 * the flag allows it. The flag is read only on Android with X.
 */
export function launchesForm(platform: string, ua: string): boolean {
  return platform === "x" && isAndroid(ua) && androidFormLaunchEnabled();
}

/**
 * Navigate this tab to `authUrl` through a GET form submit — see `OAuthLaunch`
 * for why a form and not `location.assign`. The action keeps the URL's
 * fragment (a GET submit replaces only the query); every search param becomes
 * one hidden input, repeated keys and order kept. Needs no user gesture. CSP:
 * `form-action` lists https://x.com (security-headers.ts).
 */
export function submitAuthorizeForm(authUrl: string): void {
  const url = new URL(authUrl);
  // A retry must not leave two forms behind.
  document.querySelectorAll("form[data-oauth-launch]").forEach((stale) => stale.remove());
  const form = document.createElement("form");
  form.method = "GET";
  form.action = `${url.origin}${url.pathname}${url.hash}`;
  form.dataset.oauthLaunch = "";
  form.hidden = true;
  url.searchParams.forEach((value, name) => {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value;
    form.appendChild(input);
  });
  document.body.appendChild(form);
  markFullPageNavigation();
  form.submit();
}

/**
 * The Chrome intent for `authUrl`, or null when it cannot be one (not https,
 * unparseable). The URL's own fragment (Threads' `#weblink`) is dropped from
 * the intent body — `#Intent` is the intent's fragment — and survives in the
 * fallback, which is the whole URL.
 */
export function chromeIntentUrl(authUrl: string): string | null {
  let url: URL;
  try {
    url = new URL(authUrl);
  } catch {
    return null;
  }
  if (url.protocol !== "https:") return null;
  return (
    `intent://${url.host}${url.pathname}${url.search}` +
    `#Intent;scheme=https;package=com.android.chrome;` +
    `S.browser_fallback_url=${encodeURIComponent(authUrl)};end`
  );
}

/** Whether an Android app claims `platform`'s authorize page (X, Threads). */
export function appClaimsAuthorizePage(platform: string): boolean {
  return APP_CLAIMED_PLATFORMS.has(platform);
}

/**
 * Whether a launch of `platform` from this browser goes through the Chrome
 * intent: X/Threads, in Chrome on Android, while the flag allows it. A caller
 * that must navigate from the tap itself (the intent needs its gesture) reads
 * this before it has the URL.
 */
export function launchesChromeIntent(platform: string, ua: string): boolean {
  return APP_CLAIMED_PLATFORMS.has(platform) && isAndroidChrome(ua) && androidChromeIntentEnabled();
}

/**
 * The URL to navigate to for `authUrl`: the Chrome intent for X/Threads in
 * Chrome on Android while the flag allows it, `authUrl` unchanged otherwise.
 */
export function launchUrl(authUrl: string, platform: string, ua: string): string {
  if (!launchesChromeIntent(platform, ua)) return authUrl;
  return chromeIntentUrl(authUrl) ?? authUrl;
}

export function launchKind(url: string): OAuthLaunch {
  return url.startsWith("intent://") ? "intent_chrome" : "direct";
}

/** How a launch goes: `target` is the URL to navigate to (the form's own URL for `form`). */
export interface LaunchPlan {
  launch: OAuthLaunch;
  target: string;
}

/**
 * The launch for `authUrl`, in precedence order: the form (X on Android, flag
 * on), then the Chrome intent (X/Threads in Chrome on Android, its own flag),
 * else the URL itself. Off Android this is exactly `launchUrl`.
 */
export function planLaunch(authUrl: string, platform: string, ua: string): LaunchPlan {
  if (launchesForm(platform, ua)) return { launch: "form", target: authUrl };
  const target = launchUrl(authUrl, platform, ua);
  return { launch: launchKind(target), target };
}

/** Carry out a plan: the form submit, or a flagged `location.assign`. */
export function runLaunch({ launch, target }: LaunchPlan): void {
  if (launch === "form") {
    submitAuthorizeForm(target);
    return;
  }
  markFullPageNavigation();
  window.location.assign(target);
}
