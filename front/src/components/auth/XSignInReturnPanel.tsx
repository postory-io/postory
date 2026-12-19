"use client";

import { useEffect, useRef } from "react";
import { CircleAlert } from "lucide-react";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig";
import { captureWhenReady } from "@/lib/analyticsReady";

/** 44 px touch targets below `sm`, 32 px above (as `ConnectStalledHelp`). */
const PANEL_BUTTON = "h-11 sm:h-8";

/**
 * Back on /register or /login from "Continue with X" without signing in.
 * Most often X asked for its own login first, or refused
 * the account on its page; the way on is on X's side: sign in to X, then try
 * again — or use Google or email, which the form renders below.
 *
 * The same steps as /welcome's `ConnectStalledHelp`, in sign-in words.
 * An Android form launch (`launch === "form"`) gets that help's Android variant:
 * X's login page is in this browser, so the way is logging in there;
 * "Sign in to X first" is left out — its x.com link opens the X app.
 */
export function XSignInReturnPanel({
  mode,
  entryPoint,
  launch,
  onTryAgain,
}: {
  mode: "login" | "signup";
  entryPoint: string;
  launch: string;
  onTryAgain: () => void;
}) {
  const intl = useIntl();
  const variant = launch === "form" ? "android_login" : "default";
  // Once per show; a fresh load shows it at mount, before product analytics' init.
  const shownRef = useRef(false);
  useEffect(() => {
    if (shownRef.current) return;
    shownRef.current = true;
    captureWhenReady("oauth_connect_help_shown", { platform: "x", entry_point: entryPoint, variant });
  }, [entryPoint, variant]);

  const recovery = (action: string) =>
    analytics.capture("oauth_connect_recovery", { platform: "x", entry_point: entryPoint, action, variant });

  return (
    <div
      className="space-y-3 rounded-xl border border-line2 border-l-2 border-l-wait bg-panel p-3 text-left"
      data-testid="x-auth-returned"
      data-variant={variant}
      role="status"
    >
      <p className="flex items-center gap-2 text-sm font-medium text-ink">
        <CircleAlert className="size-4 shrink-0 text-wait-text" aria-hidden />
        {variant === "android_login"
          ? intl.formatMessage({
              id: "connectors.stalled.android_login.title",
              defaultMessage: "X asks you to log in in your browser",
            })
          : intl.formatMessage({
              id: "auth.x_return.title",
              defaultMessage: "Signing in with X didn’t finish",
            })}
      </p>
      {variant === "android_login" ? (
        <p className="text-xs text-muted-foreground">
          {intl.formatMessage({
            id: "auth.x_return.android_body",
            defaultMessage:
              "On Android, X opens its sign-in in this browser. Log in to X on that page once (use “Forgot password?” there if you only use the app), then tap “Authorize app”.",
          })}
        </p>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">
            {intl.formatMessage({
              id: "auth.x_return.body",
              defaultMessage:
                "Not signed in to X in this browser? Press “Sign in to X first”, log in on X, then come back and press Try again.",
            })}
          </p>
          <p className="text-xs text-muted-foreground">
            {intl.formatMessage({
              id: "connectors.stalled.body_x",
              defaultMessage:
                "If X said “Something went wrong” or “You weren’t able to give access to the App”, X refused the sign-in for that account.",
            })}
          </p>
        </>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          size="sm"
          className={PANEL_BUTTON}
          onClick={() => {
            recovery("try_again");
            onTryAgain();
          }}
          data-testid="x-auth-return-try-again"
        >
          {intl.formatMessage({ id: "connectors.stalled.retry", defaultMessage: "Try again" })}
        </Button>
        {variant === "default" && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className={PANEL_BUTTON}
            onClick={() => {
              recovery("provider_login");
              window.open(PLATFORM_CONNECT_CONFIG.x.loginUrl, "_blank", "noopener,noreferrer");
            }}
            data-testid="x-auth-return-provider-login"
          >
            {intl.formatMessage(
              { id: "connectors.stalled.provider_login", defaultMessage: "Sign in to {platform} first" },
              { platform: "X" },
            )}
          </Button>
        )}
      </div>
      <p className="text-xs text-muted-foreground" data-testid="x-auth-return-fallback">
        {mode === "signup"
          ? intl.formatMessage({
              id: "auth.x_stall.fallback_signup",
              defaultMessage: "Or sign up with Google or email below — you can connect X later.",
            })
          : intl.formatMessage({
              id: "auth.x_stall.fallback_login",
              defaultMessage: "Or sign in with Google or email below.",
            })}
      </p>
    </div>
  );
}
