import type { IntlShape } from "react-intl";

import type { PlatformConnectConfig } from "@/components/connectors/platformConnectConfig";
import { isConnectKey, picksOnCallbackPage } from "@/lib/connectablePlatforms";
import { markOAuthPopupOpen, popupRedirectDocument } from "@/lib/oauthConnectChannel";
import {
  launchesChromeIntent,
  launchesForm,
  planLaunch,
  runLaunch,
  type LaunchPlan,
  type OAuthLaunch,
} from "@/lib/oauthLaunch";

/**
 * How the connect drawer opened the authorize URL — the `launch` property of
 * its `oauth_connect_*` events: `popup` (desktop, iOS and every launch that is
 * not same-tab), `form` (same tab, X on Android: the GET form submit X's app
 * cannot claim), `intent_chrome` (same tab, Chrome on Android, its flag on),
 * `direct` (same tab: the popup was blocked, or the intent could not be built).
 */
export type ConnectLaunch = OAuthLaunch | "popup";

/**
 * The same-tab launch's stall deadline: a navigation that works tears the
 * document down in under a second, so this races a navigation that is not
 * coming (the provider's app took it). `useRedirectStall` floors it at 30 s.
 */
export const SAME_TAB_STALL_MS = 10_000;

/**
 * Whether this browser launches `platform` (a connect tile) in the same tab —
 * every Meta tile, whose callback page finishes the connect and may ask which
 * Page or account; the form submit for X on Android, or the Chrome intent for
 * X/Threads in Chrome on Android, each while its flag is on. False on the server.
 */
export function launchesInSameTab(platform: string): boolean {
  if (typeof navigator === "undefined") return false;
  if (isConnectKey(platform) && picksOnCallbackPage(platform)) return true;
  const ua = navigator.userAgent;
  return launchesForm(platform, ua) || launchesChromeIntent(platform, ua);
}

/**
 * Open the provider in a popup: about:blank first (no universal-link
 * interception), then let the popup redirect itself — see
 * `popupRedirectDocument`. Returns the nonce the callback page claims against,
 * or `false` when the popup was blocked and nothing was opened.
 */
export function openAuthPopup(
  authUrl: string,
  config: PlatformConnectConfig,
  intl: IntlShape,
): { nonce: string | null } | false {
  const popup = window.open("about:blank", config.popupName);
  if (!popup) return false;
  // Tell the callback page (which COOP will strand in its own
  // browsing-context group) that an opener is here waiting to claim it.
  const nonce = markOAuthPopupOpen(config.messageType);
  popup.document.write(popupRedirectDocument(authUrl, config.label, intl));
  popup.document.close();
  // Belt and braces for an engine that ignores the meta refresh. Reading
  // `location.href` throws once the popup is cross-origin, which is
  // exactly the case where there is nothing left to do.
  setTimeout(() => {
    try {
      const here = popup.location.href;
      if (!popup.closed && (!here || here === "about:blank")) {
        popup.location.href = authUrl;
      }
    } catch {
      /* already navigated to the provider */
    }
  }, 200);
  return { nonce };
}

/**
 * The plan of a same-tab launch: the form for X on Android, the Chrome intent
 * for X/Threads in Chrome on Android, else the URL itself (`planLaunch`). A
 * popup cannot carry either, and the intent is honoured only from a user
 * gesture — so the caller navigates with `navigateSameTab` in the tap itself,
 * from a prefetched URL. The form needs no gesture: an awaited URL is fine.
 */
export function sameTabTarget(authUrl: string, platform: string): LaunchPlan {
  return planLaunch(authUrl, platform, window.navigator.userAgent);
}

/** Leave this tab for the plan: the form submit, or `location.assign`. */
export function navigateSameTab(plan: LaunchPlan): void {
  runLaunch(plan);
}
