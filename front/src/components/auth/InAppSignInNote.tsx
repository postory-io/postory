"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Copy, Smartphone } from "lucide-react";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { detectInAppBrowser, type InAppBrowserInfo } from "@/lib/inAppBrowser";
import { captureWhenReady } from "@/lib/analyticsReady";

export type InAppProvider = "X" | "Google";

export interface InAppSignIn {
  /** The app's built-in browser this page stands in, where X and Google cannot finish. */
  browser: InAppBrowserInfo | null;
  /** The button tapped here and stopped, until the person chooses to try anyway. */
  held: { provider: InAppProvider } | null;
  copied: boolean;
  /** The clipboard refused: the link is shown to copy by hand. */
  manual: boolean;
  copy: () => Promise<boolean>;
  /** A tap on X or Google: true when it is stopped here, with the link copied instead. */
  hold: (provider: InAppProvider) => boolean;
  tryHere: () => void;
}

/**
 * Which built-in browser the sign-in page stands in, or null where sign-in works.
 * A t.co referrer alone is a hint for a phone only: on a computer it is an
 * ordinary browser.
 */
function signInDeadEnd(): InAppBrowserInfo | null {
  const info = detectInAppBrowser();
  if (!info) return null;
  return info.os === "other" && !detectInAppBrowser(window.navigator.userAgent, "") ? null : info;
}

/**
 * The Google app on iPhone signs in with Google as Safari does (2 of 2 who tapped
 * it got in, 11-20 and 12-03), but X does not come back to it: 3 of 13 who tapped
 * X there since 09-01 reached our callback, against 40 of 99 in Safari.
 * There only the X tap is held, and the note shows only once it is.
 */
function onlyXDeadEnd(info: InAppBrowserInfo | null): boolean {
  return info?.app === "Google" && info.os === "ios";
}

/**
 * /register and /login inside an app's built-in browser (Gemini, Instagram,
 * TikTok, an Android WebView…): Google refuses sign-in in an embedded browser and
 * X's page does not come back to it. The note says so before they try, gives the
 * page's own link to open in Safari or Chrome, and points at email, which works
 * anywhere. 12-13: an iPhone visitor in the Gemini app started X
 * sign-up 3 times and Google 4 times in 9 min; no callback reached us.
 *
 * The note alone was not read: on 12-16 the next Gemini visitor saw it twice,
 * tapped X 4 and 11 s later and was lost both times. So the first
 * tap does not leave: it copies the link and says where to open it. Detection is
 * advisory, so "Try here anyway" lets the buttons through, and a browser known
 * only by its referrer is never held.
 */
export function useInAppSignIn(surface: "register" | "login"): InAppSignIn {
  // Client-only: the server render has no user agent to read.
  const [browser, setBrowser] = useState<InAppBrowserInfo | null>(null);
  const [held, setHeld] = useState<{ provider: InAppProvider } | null>(null);
  const [allowed, setAllowed] = useState(false);
  const [copied, setCopied] = useState(false);
  const [manual, setManual] = useState(false);

  useEffect(() => {
    const info = signInDeadEnd();
    setBrowser(info);
    if (info && !onlyXDeadEnd(info)) {
      captureWhenReady("signin_inapp_notice_shown", {
        surface,
        detected_app: info.app,
        detected_os: info.os,
      });
    }
  }, [surface]);

  const copy = async () => {
    try {
      if (!navigator.clipboard?.writeText) throw new Error("clipboard_unavailable");
      await navigator.clipboard.writeText(window.location.href);
      setCopied(true);
      analytics.capture("signin_inapp_link_copied", { surface, detected_app: browser?.app });
      return true;
    } catch {
      // Copy blocked (common in embedded browsers): the field in the note is the way.
      setManual(true);
      return false;
    }
  };

  const hold = (provider: InAppProvider) => {
    if (!browser || allowed || !detectInAppBrowser(window.navigator.userAgent, "")) return false;
    if (provider !== "X" && onlyXDeadEnd(browser)) return false;
    // A new object each time: a second tap brings the note back into view too.
    setHeld({ provider });
    void copy().then((linkCopied) => {
      analytics.capture("signin_inapp_tap_held", {
        surface,
        provider: provider.toLowerCase(),
        detected_app: browser.app,
        detected_os: browser.os,
        link_copied: linkCopied,
      });
    });
    return true;
  };

  const tryHere = () => {
    setAllowed(true);
    setHeld(null);
    analytics.capture("signin_inapp_try_anyway", { surface, detected_app: browser?.app });
  };

  return { browser, held, copied, manual, copy, hold, tryHere };
}

export function InAppSignInNote({ surface, signIn }: { surface: "register" | "login"; signIn: InAppSignIn }) {
  const intl = useIntl();
  const { browser, held, copied, manual, copy, tryHere } = signIn;
  const noteRef = useRef<HTMLDivElement>(null);

  // The tap was on a button below: the answer to it must be on the screen.
  useEffect(() => {
    if (held) noteRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" });
  }, [held]);

  if (!browser || (onlyXDeadEnd(browser) && !held)) return null;

  const href = typeof window === "undefined" ? "" : window.location.href;
  const browserName =
    browser.os === "ios"
      ? "Safari"
      : browser.os === "android"
        ? "Chrome"
        : intl.formatMessage({ id: "auth.inapp.your_browser", defaultMessage: "your browser" });

  return (
    <div
      ref={noteRef}
      className="space-y-3 rounded-xl border border-line2 border-l-2 border-l-wait bg-panel p-3 text-left"
      data-testid="inapp-signin-note"
      role="status"
    >
      <p className="flex items-center gap-2 text-sm font-medium text-ink">
        <Smartphone className="size-4 shrink-0 text-wait-text" aria-hidden />
        {intl.formatMessage(
          { id: "auth.inapp.title", defaultMessage: "Open this page in {browser}" },
          { browser: browserName },
        )}
      </p>
      <p className="text-xs text-muted-foreground">
        {held
          ? copied
            ? intl.formatMessage({
                id: "auth.inapp.held_copied",
                defaultMessage:
                  "{provider} can’t finish signing you in here, so we copied this page’s link. Open {browser} and paste it, or use email below.",
              }, { provider: held.provider, browser: browserName })
            : intl.formatMessage({
                id: "auth.inapp.held_copy",
                defaultMessage:
                  "{provider} can’t finish signing you in here. Copy the link, open {browser} and paste it, or use email below.",
              }, { provider: held.provider, browser: browserName })
          : surface === "register"
          ? intl.formatMessage({
              id: "auth.inapp.body_signup",
              defaultMessage:
                "Google and X sign-in can’t finish inside an app’s built-in browser. Copy the link and open it in {browser}, or sign up with email below.",
            }, { browser: browserName })
          : intl.formatMessage({
              id: "auth.inapp.body_login",
              defaultMessage:
                "Google and X sign-in can’t finish inside an app’s built-in browser. Copy the link and open it in {browser}, or sign in with email below.",
            }, { browser: browserName })}
      </p>
      <Button
        type="button"
        size="sm"
        variant="outline"
        className="h-11 gap-2 sm:h-8"
        onClick={() => void copy()}
        data-testid="inapp-signin-copy"
      >
        {copied ? <Check className="size-4" aria-hidden /> : <Copy className="size-4" aria-hidden />}
        {copied
          ? intl.formatMessage({ id: "auth.inapp.copied", defaultMessage: "Link copied" })
          : intl.formatMessage({ id: "auth.inapp.copy", defaultMessage: "Copy link" })}
      </Button>
      {held && (
        <button
          type="button"
          className="ml-3 text-xs text-dim underline underline-offset-2"
          onClick={tryHere}
          data-testid="inapp-signin-try-here"
        >
          {intl.formatMessage({ id: "auth.inapp.try_here", defaultMessage: "Try here anyway" })}
        </button>
      )}
      {manual && (
        <Input
          readOnly
          value={href}
          onFocus={(e) => e.currentTarget.select()}
          aria-label={intl.formatMessage({ id: "auth.inapp.link_label", defaultMessage: "Page link" })}
          data-testid="inapp-signin-link"
        />
      )}
    </div>
  );
}
