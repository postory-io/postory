"use client";

import { useSyncExternalStore } from "react";
import { useIntl } from "react-intl";

const subscribeNoop = () => () => {};
const readUserAgent = () => navigator.userAgent;
const serverUserAgent = () => "";

/** iOS or Android, by user agent (the same split `detectInAppBrowser` makes). */
export const isPhoneUserAgent = (ua: string): boolean => /android|iphone|ipad|ipod/i.test(ua);

/**
 * What Meta asks a phone for. Threads' authorize page opens
 * in the browser, where a phone that signed in to Threads or Instagram in the
 * app has no session: Meta shows a cookie wall, "Choose how you want to create
 * a Threads account", then an Instagram username + password form. Most phone
 * users leave there with nothing (`oauth_connect_stalled`, no callback), so the
 * drawer says it before the tap. On that choice screen sign-in is a small grey
 * "Log in" under two sign-up buttons; each language names it in the word Meta's
 * own page shows (read live 12-24). Phones only; null on the server and
 * desktop.
 */
export function ThreadsPhoneSignInNote() {
  const intl = useIntl();
  const ua = useSyncExternalStore(subscribeNoop, readUserAgent, serverUserAgent);
  if (!isPhoneUserAgent(ua)) return null;
  return (
    <p className="text-xs text-muted-foreground" data-testid="threads-phone-signin-note">
      {intl.formatMessage({
        id: "connectors.drawer.threads.phone_signin_note",
        defaultMessage:
          "Threads opens in your browser. If it asks how to create an account, tap the small “Log in” under the buttons and use your Instagram username and password. No password? Reset it in the Instagram app first.",
      })}
    </p>
  );
}
