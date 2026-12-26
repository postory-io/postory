"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";
import { CircleAlert } from "lucide-react";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { launchesForm } from "@/lib/oauthLaunch";
import type { PlatformId } from "@/lib/connectablePlatforms";

/** 44 px touch targets below `sm`, the `sm` size's 32 px above (as `BrowserHandoffPanel`). */
const PANEL_BUTTON = "h-11 sm:h-8";

/**
 * Which help a stall gets, the `variant` of `oauth_connect_help_shown`:
 * `android_login` when this browser launches X by the form submit (Android),
 * `default` everywhere else.
 */
export type ConnectStalledHelpVariant = "default" | "android_login";

const subscribeNoop = () => () => {};
const readXFormLaunch = () => launchesForm("x", navigator.userAgent);
const serverXFormLaunch = () => false;

/** Whether this browser launches X through the form submit; false on the server. */
export function useLaunchesXForm(): boolean {
  return useSyncExternalStore(subscribeNoop, readXFormLaunch, serverXFormLaunch);
}

interface ConnectStalledHelpProps {
  platform: PlatformId;
  platformLabel: string;
  entryPoint?: string;
  onRetry: () => void;
  onProviderLogin: () => void;
}

/**
 * A stalled connect in a regular browser (no in-app browser detected, not the
 * Android app-opened mode). The way out is on the provider's side. On X it is
 * most often the "I trust this app" box: X keeps "Authorize app" disabled
 * until it is ticked, and users who miss it never come back
 * so that step comes first. Otherwise the provider
 * refused the sign-in on its own page (X's "Something went wrong. You weren't
 * able to give access to the App"): unlock the account, sign in with the right
 * one, then try again. On Threads the usual stop is Meta's own page offering
 * only sign-up buttons to a person with no session, so its line says where
 * "Log in" is. The
 * in-app-browser handoff ("Open Postory in Safari or Chrome") would be wrong
 * here: the user is already in one.
 *
 * X on Android (the form launch) gets its own variant: the
 * form keeps X's authorize page in the browser, where an app-only user has no X
 * session, so X asks them to log in and they come Back (3 of 3 returners, prod
 * 10-27..10-29). The way out is logging in on that page, not a refusal to clear;
 * "Sign in to X first" is left out — its x.com link opens the X app there.
 */
export function ConnectStalledHelp({
  platform,
  platformLabel,
  entryPoint,
  onRetry,
  onProviderLogin,
}: ConnectStalledHelpProps) {
  const intl = useIntl();
  const values = { platform: platformLabel };
  const panelRef = useRef<HTMLDivElement>(null);
  const xFormLaunch = useLaunchesXForm();
  const variant: ConnectStalledHelpVariant =
    platform === "x" && xFormLaunch ? "android_login" : "default";
  // On a phone the drawer's permissions list fills the screen, so the panel
  // would appear below the fold, its Try again cut off. (jsdom has no scrollIntoView.)
  useEffect(() => {
    panelRef.current?.scrollIntoView?.({ block: "nearest" });
  }, []);
  // Once per show: a remount is a new show, StrictMode's re-run is not.
  const shownRef = useRef(false);
  useEffect(() => {
    if (shownRef.current) return;
    shownRef.current = true;
    analytics.capture("oauth_connect_help_shown", { platform, entry_point: entryPoint, variant });
  }, [platform, entryPoint, variant]);

  if (variant === "android_login") {
    return (
      <div
        ref={panelRef}
        className="space-y-3 rounded-lg border border-wait/40 bg-wait/5 p-3"
        data-testid="connect-stalled-help"
        data-variant={variant}
      >
        <p className="flex items-center gap-2 text-sm font-medium">
          <CircleAlert className="size-4 shrink-0 text-wait-text" aria-hidden />
          {intl.formatMessage({
            id: "connectors.stalled.android_login.title",
            defaultMessage: "X asks you to log in in your browser",
          })}
        </p>
        <p className="text-xs text-muted-foreground">
          {intl.formatMessage({
            id: "connectors.stalled.android_login.body",
            defaultMessage:
              "On Android, X opens its sign-in in this browser — the X app can’t approve a connection. Log in to X on that page once (use “Forgot password?” there if you only use the app), then tick “I trust this app” and tap “Authorize app”. You’ll come back here connected.",
          })}
        </p>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" className={PANEL_BUTTON} onClick={onRetry}>
            {intl.formatMessage({ id: "connectors.stalled.retry", defaultMessage: "Try again" })}
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div
      ref={panelRef}
      className="space-y-3 rounded-lg border border-wait/40 bg-wait/5 p-3"
      data-testid="connect-stalled-help"
      data-variant={variant}
    >
      <p className="flex items-center gap-2 text-sm font-medium">
        <CircleAlert className="size-4 shrink-0 text-wait-text" aria-hidden />
        {intl.formatMessage(
          { id: "connectors.stalled.title", defaultMessage: "{platform} didn’t finish connecting" },
          values,
        )}
      </p>
      <p className="text-xs text-muted-foreground">
        {platform === "x"
          ? intl.formatMessage({
              id: "connectors.stalled.body_x_steps",
              defaultMessage:
                "X didn’t send you back to Postory. These steps usually fix it:",
            })
          : platform === "threads"
          ? intl.formatMessage({
              id: "connectors.stalled.body_threads",
              defaultMessage:
                "If Threads asks how to create an account, choose the small “Log in” under the buttons and use your Instagram username and password. No password? Reset it in the Instagram app first.",
            })
          : intl.formatMessage(
              {
                id: "connectors.stalled.body",
                defaultMessage:
                  "If {platform} showed an error, it refused the sign-in for that account.",
              },
              values,
            )}
      </p>
      <ol className="list-decimal space-y-1 pl-4 text-xs text-muted-foreground">
        {platform === "x" && (
          <li data-testid="connect-stalled-trust-step">
            {intl.formatMessage({
              id: "connectors.stalled.step_trust_x",
              defaultMessage:
                "On X’s page, tick “I trust this app”, then press “Authorize app” — it stays greyed out until you do.",
            })}
          </li>
        )}
        <li>
          {intl.formatMessage(
            {
              id: "connectors.stalled.step_unlock",
              defaultMessage:
                "Open {platform} and clear any lock, verification or “confirm it’s you” prompt.",
            },
            values,
          )}
        </li>
        <li>
          {intl.formatMessage(
            {
              id: "connectors.stalled.step_switch",
              defaultMessage:
                "Sign out of {platform}, then sign in with only the account you want to connect.",
            },
            values,
          )}
        </li>
        <li>
          {intl.formatMessage({
            id: "connectors.stalled.step_retry",
            defaultMessage: "Come back here and press Try again.",
          })}
        </li>
      </ol>
      <p className="text-xs text-muted-foreground">
        {intl.formatMessage({
          id: "connectors.stalled.private_window",
          defaultMessage:
            "Wrong account keeps signing in? Open Postory in a private window and connect there.",
        })}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" className={PANEL_BUTTON} onClick={onRetry}>
          {intl.formatMessage({ id: "connectors.stalled.retry", defaultMessage: "Try again" })}
        </Button>
        <Button size="sm" variant="outline" className={PANEL_BUTTON} onClick={onProviderLogin}>
          {intl.formatMessage(
            { id: "connectors.stalled.provider_login", defaultMessage: "Sign in to {platform} first" },
            values,
          )}
        </Button>
      </div>
    </div>
  );
}
