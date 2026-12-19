"use client";

import { Smartphone } from "lucide-react";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";

/**
 * "Continue with X" on Android left the page standing: X's app claimed the
 * sign-in page (the form launch killed by its flag, or a browser that hands
 * form submits to apps too). Says so, offers Try again (a fresh attempt), how
 * to stop the app claiming x.com links, and points at the Google and email
 * sign-in the form already renders below.
 */
export function XSignInStallPanel({
  mode,
  entryPoint,
  onTryAgain,
}: {
  mode: "login" | "signup";
  entryPoint: string;
  onTryAgain: () => void;
}) {
  const intl = useIntl();
  const values = { platform: "X" };
  return (
    <div
      className="space-y-3 rounded-xl border border-line2 border-l-2 border-l-wait bg-panel p-3 text-left"
      data-testid="x-auth-stalled"
      role="status"
    >
      <p className="flex items-center gap-2 text-sm font-medium text-ink">
        <Smartphone className="size-4 shrink-0 text-wait-text" aria-hidden />
        {intl.formatMessage({
          id: "auth.x_stall.title",
          defaultMessage: "X opened its app instead of the sign-in page",
        })}
      </p>
      <p className="text-xs text-muted-foreground">
        {intl.formatMessage({
          id: "auth.x_stall.body",
          defaultMessage:
            "Signing in with X has to finish in this browser. Press Try again to reopen X’s sign-in page here.",
        })}
      </p>
      <p className="text-xs text-muted-foreground">
        {intl.formatMessage(
          {
            id: "connectors.handoff.open_by_default_tip",
            defaultMessage:
              "Keeps opening the {platform} app? On your phone: Settings → Apps → {platform} → Open by default → turn off “Open supported links”, then press Try again.",
          },
          values,
        )}
      </p>
      <Button
        type="button"
        size="sm"
        variant="outline"
        className="h-11 sm:h-8"
        onClick={() => {
          analytics.capture("oauth_connect_recovery", {
            platform: "x",
            entry_point: entryPoint,
            action: "try_again_app_opened",
          });
          onTryAgain();
        }}
        data-testid="x-auth-try-again"
      >
        {intl.formatMessage({ id: "connectors.stalled.retry", defaultMessage: "Try again" })}
      </Button>
      <p className="text-xs text-muted-foreground" data-testid="x-auth-stall-fallback">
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
