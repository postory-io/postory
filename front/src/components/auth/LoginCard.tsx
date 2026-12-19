"use client";

import { useEffect, useMemo } from "react";
import { useSearchParams } from "next/navigation";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { AuthPanel } from "@/components/auth/AuthPanel";
import { LoginForm } from "@/components/auth/LoginForm";
import { LOGIN_SUBHEADING } from "@/components/auth/loginCopy";
import { useAuth } from "@/hooks/useAuth";
import { movedLoginIntent } from "@/lib/movedIntent";
import { analyticsReadyWithin } from "@/lib/analyticsReady";
import { markFullPageNavigation } from "@/services/api";

/** The longest a moved sign-in waits for analytics before it leaves. */
const MOVED_CAPTURE_WAIT_MS = 2500;

/** The /login card — client so its heading follows the visitor's locale (the page keeps server metadata). */
export function LoginCard() {
  const intl = useIntl();
  const searchParams = useSearchParams();
  const { isAuthenticated, isLoading } = useAuth();
  // A browser-cached old page that moved to another product sends a signed-out
  // visitor here with `next` into a removed path: send them to that page there,
  // which runs its own sign-in. A signed-in user is the auth layout's to route
  // (the moved modal in the app).
  const next = searchParams.get("next");
  const moved = useMemo(() => movedLoginIntent(next), [next]);
  const leaving = !!moved && !isLoading && !isAuthenticated;

  useEffect(() => {
    if (!leaving || !moved) return;
    let cancelled = false;
    // Bounded wait for product analytics init, beacon so the event survives the unload;
    // analytics never holds or breaks the navigation.
    void analyticsReadyWithin(MOVED_CAPTURE_WAIT_MS).then((ready) => {
      if (cancelled) return;
      if (ready) {
        try {
          analytics.capture(
            "moved_intent_redirected",
            { ref: null, next_path: moved.nextPath, product: moved.product, surface: "login" },
            { transport: "sendBeacon", send_instantly: true },
          );
        } catch {
          /* analytics never breaks the navigation */
        }
      }
      markFullPageNavigation();
      window.location.replace(moved.destination);
    });
    return () => {
      cancelled = true;
    };
  }, [leaving, moved]);

  if (leaving) return null;

  // An AI app (ChatGPT, Claude…) sent them here to connect Postory, often with no account yet: "Welcome back" told them
  // nothing about what they came for.
  const connecting = !!next && /^\/ai-apps\/connect(\?|$)/.test(next);

  return (
    <AuthPanel
      title={connecting
        ? intl.formatMessage({ id: "auth.login.connect_heading", defaultMessage: "Connect your AI app" })
        : intl.formatMessage({ id: "auth.login.heading", defaultMessage: "Welcome back" })}
      description={connecting
        ? intl.formatMessage({
            id: "auth.login.connect_subheading",
            defaultMessage: "Sign in to Postory to finish. New here? Continue with X or Google, or sign up below.",
          })
        : intl.formatMessage(LOGIN_SUBHEADING)}
    >
      <LoginForm />
    </AuthPanel>
  );
}
