"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AlertCircle, CheckCircle2, ExternalLink, Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { captureWhenReady } from "@/lib/analyticsReady";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useAuth } from "@/hooks/useAuth";
import { useUrlCredential } from "@/hooks/useUrlCredential";
import { detectInAppBrowser, type InAppBrowserInfo } from "@/lib/inAppBrowser";
import { ApiError, markFullPageNavigation } from "@/services/api";
import { exchangeBrowserHandoff } from "@/services/auth";
import { platformName } from "@/lib/platformNames";
import { StatusFrame } from "@/components/auth/StatusFrame";

type HandoffStatus = "loading" | "in_app" | "switch" | "success" | "error" | "missing";
type CopyState = "idle" | "copied" | "blocked";

const SAFE_DESTINATION = /^\/(welcome|accounts)\?connect=(x|threads|bluesky|linkedin|instagram|facebook|youtube|pinterest|tiktok)$/;

// A link the server asked to confirm stays unspent while the card shows; the
// address bar no longer holds it, so a reload would lose it. Kept for this tab
// only, until it is confirmed, cancelled or refused.
const PENDING_KEY = "postory_handoff_pending";

const readPending = (): string | null => {
  try {
    return window.sessionStorage.getItem(PENDING_KEY);
  } catch {
    return null;
  }
};

const writePending = (value: string | null) => {
  try {
    if (value) window.sessionStorage.setItem(PENDING_KEY, value);
    else window.sessionStorage.removeItem(PENDING_KEY);
  } catch {
    // Storage blocked: a reload then needs the link again, as before.
  }
};

export default function BrowserHandoffPage() {
  const intl = useIntl();
  // Unlike old reset/verification links, browser handoff credentials have
  // never shipped in the query. Refuse that form so no new path can normalize
  // a session credential appearing in nginx or Cloudflare logs.
  const urlTicket = useUrlCredential("token", false);
  const ticket = urlTicket === undefined ? undefined : (urlTicket ?? readPending());
  const attempted = useRef(false);
  const [status, setStatus] = useState<HandoffStatus>("loading");
  // The browser's own session first: a dead token may give way to another stored account.
  const { user, isLoading: sessionLoading } = useAuth();
  // The browser is not signed in as the link's account (signed out, or as another
  // user): the server asked first. The link is unspent; whose it is, and the network it connects.
  const [pendingSwitch, setPendingSwitch] = useState<{
    ticket: string;
    email: string | null;
    network: string | null;
  } | null>(null);
  const [errorKind, setErrorKind] = useState<"temporary" | "expired">("expired");
  // Detected once on the client (null on the server); it only shows once the
  // ticket is read after mount, so the server and first client render match.
  const [inApp] = useState<InAppBrowserInfo | null>(() =>
    typeof window === "undefined" ? null : detectInAppBrowser(),
  );
  const [override, setOverride] = useState(false);
  const blockedSent = useRef(false);
  const [copy, setCopy] = useState<CopyState>("idle");

  const exchange = useCallback((value: string, confirmSwitch = false) => {
    attempted.current = true;
    exchangeBrowserHandoff(value, confirmSwitch)
      .then((response) => {
        writePending(null);
        const destination = SAFE_DESTINATION.test(response.destination)
          ? response.destination
          : "/settings/channels";
        setStatus("success");
        captureWhenReady("oauth_browser_handoff_exchanged", { destination });
        markFullPageNavigation();
        window.location.replace(destination);
      })
      .catch((error) => {
        if (error instanceof ApiError && error.code === "account_switch_required") {
          const email = error.body?.email_masked;
          const destination = error.body?.destination;
          const match = typeof destination === "string" ? SAFE_DESTINATION.exec(destination) : null;
          writePending(value);
          setPendingSwitch({
            ticket: value,
            email: typeof email === "string" ? email : null,
            network: match ? match[2] : null,
          });
          setStatus("switch");
          captureWhenReady("oauth_browser_handoff_switch_asked", { signed_in: Boolean(user) });
          return;
        }
        const temporary = error instanceof ApiError && error.status === 503;
        if (!temporary) writePending(null);
        setErrorKind(temporary ? "temporary" : "expired");
        setStatus("error");
        captureWhenReady("oauth_browser_handoff_failed", {
          reason: temporary ? "exchange_unavailable" : "invalid_or_expired",
        });
        if (!(error instanceof ApiError)) {
          console.error("Browser handoff exchange failed:", error);
        }
      });
  }, [user]);

  useEffect(() => {
    if (ticket === undefined || attempted.current) return;
    if (!ticket || sessionLoading) return;

    // The link was opened inside another app's browser (Google app, X,
    // Instagram…): that browser's session dies with the app, so spending the
    // one-time ticket here sends the user back to the same handoff panel with
    // a dead link. Hold the ticket and point them at the real browser.
    // Detection is advisory, so "Continue here anyway" still exchanges.
    if (inApp && !override) {
      if (!blockedSent.current) {
        blockedSent.current = true;
        captureWhenReady("oauth_browser_handoff_blocked_in_app", {
          detected_app: inApp.app,
          detected_os: inApp.os,
        });
      }
      return;
    }

    exchange(ticket);
  }, [ticket, inApp, override, sessionLoading, exchange]);

  const continueAnyway = () => {
    if (!ticket) return;
    captureWhenReady("oauth_browser_handoff_continue_anyway", {
      detected_app: inApp?.app ?? null,
      detected_os: inApp?.os ?? null,
    });
    setOverride(true);
  };

  const confirmSwitch = () => {
    if (!pendingSwitch) return;
    captureWhenReady("oauth_browser_handoff_switch_confirmed");
    setStatus("loading");
    exchange(pendingSwitch.ticket, true);
  };

  const copyLink = () => {
    if (!ticket) return;
    // useUrlCredential scrubbed the fragment from the address bar, so the
    // link is rebuilt here; it goes to the clipboard only, never to an event.
    const link = `${window.location.origin}/browser-handoff#token=${encodeURIComponent(ticket)}`;
    const write = navigator.clipboard?.writeText(link);
    if (!write) {
      setCopy("blocked");
      return;
    }
    write.then(
      () => setCopy("copied"),
      () => setCopy("blocked"),
    );
  };

  const held = Boolean(ticket) && inApp !== null && !override && status === "loading";
  const visibleStatus: HandoffStatus =
    ticket === null && status === "loading" ? "missing" : held ? "in_app" : status;
  const missing = visibleStatus === "missing";
  const failed = visibleStatus === "error" || missing;
  const browser = inApp?.os === "ios" ? "safari" : inApp?.os === "android" ? "chrome" : "other";
  // Asked with no session of another user here: a sign-in to confirm, not a switch.
  const signingIn = visibleStatus === "switch" && !user;
  const confirmValues = {
    hasEmail: pendingSwitch?.email ? "yes" : "no",
    email: pendingSwitch?.email ?? "",
    known: pendingSwitch?.network ? "yes" : "no",
    network: platformName(pendingSwitch?.network),
  };

  const title =
    visibleStatus === "loading"
      ? intl.formatMessage({ id: "browser_handoff.title_loading", defaultMessage: "Opening Postory securely" })
      : visibleStatus === "success"
        ? intl.formatMessage({ id: "browser_handoff.title_success", defaultMessage: "You're signed in" })
        : visibleStatus === "in_app"
          ? intl.formatMessage(
              {
                id: "browser_handoff.in_app_title",
                defaultMessage:
                  "Open this link in {browser, select, safari {Safari} chrome {Chrome} other {your browser}}",
              },
              { browser },
            )
          : signingIn
            ? intl.formatMessage(
                {
                  id: "browser_handoff.confirm_title",
                  defaultMessage: "{hasEmail, select, yes {Continue as {email}?} other {Continue to Postory?}}",
                },
                confirmValues,
              )
          : visibleStatus === "switch"
            ? intl.formatMessage({ id: "browser_handoff.switch_title", defaultMessage: "Switch accounts?" })
            : intl.formatMessage({ id: "browser_handoff.title_unavailable", defaultMessage: "Secure link unavailable" });

  const description =
    visibleStatus === "loading" || visibleStatus === "success"
      ? intl.formatMessage({
          id: "browser_handoff.restoring",
          defaultMessage: "Restoring your session in this browser…",
        })
      : visibleStatus === "in_app"
        ? intl.formatMessage(
            {
              id: "browser_handoff.in_app_body",
              defaultMessage:
                "You're inside {known, select, yes {the {app} app's browser} other {another app's browser}}, which won't keep you signed in. Your secure link hasn't been used and still works once you paste it into {browser, select, safari {Safari} chrome {Chrome or your default browser} other {Safari, Chrome or your default browser}}.",
            },
            {
              known: inApp && inApp.app !== "other app" ? "yes" : "no",
              app: inApp?.app ?? "",
              browser,
            },
          )
        : signingIn
          ? intl.formatMessage(
              {
                id: "browser_handoff.confirm_body",
                defaultMessage:
                  "This link signs you in to Postory{hasEmail, select, yes { as {email}} other {}}{known, select, yes { and connects {network} to that account} other {}}. If you didn't create this link yourself, cancel.",
              },
              confirmValues,
            )
        : visibleStatus === "switch"
          ? intl.formatMessage(
              {
                id: "browser_handoff.switch_body",
                defaultMessage:
                  "This link signs you in as {email}.{known, select, yes { You're signed in here as {current}.} other {}} Channels you connect next go to {email}. If you didn't create this link, stay signed in.",
              },
              {
                email: pendingSwitch?.email ?? intl.formatMessage({ id: "browser_handoff.switch_other", defaultMessage: "another account" }),
                known: user?.email ? "yes" : "no",
                current: user?.email ?? "",
              },
            )
        : missing
          ? intl.formatMessage({
              id: "browser_handoff.missing",
              defaultMessage: "This page needs the secure link created inside Postory.",
            })
          : errorKind === "temporary"
            ? intl.formatMessage({
                id: "browser_handoff.error_unavailable",
                defaultMessage:
                  "Secure browser links are temporarily unavailable. Return to Postory in the original app and try again.",
              })
            : intl.formatMessage({
                id: "browser_handoff.error_expired",
                defaultMessage:
                  "This secure link has expired or was already used. Return to Postory in the original app and create a new one.",
              });

  return (
    <StatusFrame>
      <Card className="w-full">
        <CardHeader>
          <CardTitle className="flex items-center gap-2.5">
            {visibleStatus === "loading" && <Loader2 className="size-5 shrink-0 animate-spin text-spot-text" />}
            {visibleStatus === "success" && <CheckCircle2 className="size-5 shrink-0 text-run-text" />}
            {visibleStatus === "switch" && <AlertCircle className="size-5 shrink-0 text-wait-text" />}
            {visibleStatus === "in_app" && <ExternalLink className="size-5 shrink-0 text-spot-text" />}
            {failed && <AlertCircle className="size-5 shrink-0 text-block-text" />}
            {title}
          </CardTitle>
          <CardDescription>{description}</CardDescription>
        </CardHeader>
        {visibleStatus === "in_app" && (
          <CardContent className="space-y-3">
            <p className="text-sm text-muted-foreground">
              {intl.formatMessage(
                {
                  id: "browser_handoff.in_app_steps",
                  defaultMessage:
                    "{browser, select, safari {Copy the link, open Safari from your Home Screen, and paste it into the address bar.} chrome {Copy the link, open Chrome or your default browser, and paste it into the address bar.} other {Copy the link, then paste it into Safari, Chrome, or your default browser.}}",
                },
                { browser },
              )}
            </p>
            <Button variant="accent" className="h-12 w-full hover:bg-ink hover:text-background" onClick={copyLink} data-testid="browser-handoff-copy-link">
              {copy === "copied"
                ? intl.formatMessage({ id: "browser_handoff.link_copied", defaultMessage: "Link copied" })
                : intl.formatMessage({ id: "browser_handoff.copy_link", defaultMessage: "Copy link" })}
            </Button>
            {copy === "blocked" && (
              <p role="alert" className="text-sm text-block-text">
                {intl.formatMessage({
                  id: "browser_handoff.copy_blocked",
                  defaultMessage:
                    "Copy was blocked here. Paste the link you copied in Postory instead — it still works.",
                })}
              </p>
            )}
            <Button
              variant="outline"
              className="h-12 w-full border-line2 hover:border-spot-text hover:bg-transparent hover:text-spot-text"
              onClick={continueAnyway}
              data-testid="browser-handoff-continue-anyway"
            >
              {intl.formatMessage({ id: "browser_handoff.continue_anyway", defaultMessage: "Continue here anyway" })}
            </Button>
          </CardContent>
        )}
        {signingIn && (
          <CardContent className="space-y-3">
            <Button
              variant="accent"
              className="h-12 w-full hover:bg-ink hover:text-background"
              onClick={confirmSwitch}
              data-testid="browser-handoff-continue"
            >
              {intl.formatMessage(
                {
                  id: "browser_handoff.confirm_continue",
                  defaultMessage: "{known, select, yes {Continue and connect {network}} other {Continue}}",
                },
                confirmValues,
              )}
            </Button>
            <Button
              asChild
              variant="outline"
              className="h-12 w-full border-line2 hover:border-spot-text hover:bg-transparent hover:text-spot-text"
            >
              <Link href="/login" onClick={() => writePending(null)} data-testid="browser-handoff-cancel">
                {intl.formatMessage({ id: "browser_handoff.confirm_cancel", defaultMessage: "Cancel" })}
              </Link>
            </Button>
          </CardContent>
        )}
        {visibleStatus === "switch" && !signingIn && (
          <CardContent className="space-y-3">
            <Button asChild variant="accent" className="h-12 w-full hover:bg-ink hover:text-background">
              <Link href="/settings/channels" onClick={() => writePending(null)} data-testid="browser-handoff-stay">
                {intl.formatMessage({ id: "browser_handoff.switch_stay", defaultMessage: "Stay signed in" })}
              </Link>
            </Button>
            <Button
              variant="outline"
              className="h-12 w-full border-line2 hover:border-spot-text hover:bg-transparent hover:text-spot-text"
              onClick={confirmSwitch}
              data-testid="browser-handoff-switch"
            >
              {intl.formatMessage({ id: "browser_handoff.switch_confirm", defaultMessage: "Switch accounts" })}
            </Button>
          </CardContent>
        )}
        {failed && (
          <CardContent>
            <Button asChild variant="accent" className="h-12 w-full hover:bg-ink hover:text-background">
              <Link href="/login">
                {intl.formatMessage({ id: "browser_handoff.sign_in_instead", defaultMessage: "Sign in instead" })}
              </Link>
            </Button>
          </CardContent>
        )}
      </Card>
    </StatusFrame>
  );
}
