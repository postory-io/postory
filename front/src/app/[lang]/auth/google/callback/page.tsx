"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { useAuth } from "@/hooks/useAuth";
import { safeNextPath } from "@/hooks/useSafeNextPath";
import { ApiError, markFullPageNavigation } from "@/services/api";
import { readVisitorId } from "@/lib/ab/cookie";
import { peekPromoCode } from "@/lib/promoCode";
import { consumeGoogleRedirect } from "@/lib/googleRedirect";
import { captureWhenReady } from "@/lib/analyticsReady";
import {
  clearAddAccountSnapshot,
  consumeAddAccountSnapshot,
  rollbackAddAccount,
  storeAddedAccount,
} from "@/lib/addAccountRedirect";
import { refusalText } from "@/lib/apiErrorText";
import { accountCapText } from "@/components/auth/authErrorMessage";
import { exceedsAccountCap } from "@/services/storedAccounts";
import { StatusFrame } from "@/components/auth/StatusFrame";

/**
 * Landing page for the Google redirect fallback (`/auth/google/callback`),
 * used when the GIS popup could not open. Public on purpose: it is the
 * page that creates the session. The access token comes back in the URL
 * fragment and is exchanged exactly as the popup path does.
 *
 * Every capture goes through `captureWhenReady`: this page's events fire at
 * mount, before the deferred analytics.init(), and a raw capture there is dropped
 * (no redirect_* google_login_failed was ever recorded).
 */
export default function GoogleCallbackPage() {
  const intl = useIntl();
  const { loginWithGoogle, isAuthenticated, isLoading } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [capExceeded, setCapExceeded] = useState(false);
  // A return this tab did not start (no stash, or a state that doesn't match),
  // decided once auth has loaded: see the effect below.
  const [unmatched, setUnmatched] = useState<{ detail: string; message: string } | null>(null);
  const processedRef = useRef(false);
  const unmatchedHandledRef = useRef(false);

  // Android's redirect leaves history as [/login, accounts.google.com, /welcome]:
  // Back from a signed-in page goes through Google, which re-lands here with a
  // fresh fragment but the stash already consumed. A signed-in
  // user has nothing to finish, so send them back to the app instead of an error
  // card. Waits for auth to load so the error never flashes first; signed out,
  // the error card is today's (`shownError` below).
  useEffect(() => {
    if (!unmatched || isLoading || unmatchedHandledRef.current) return;
    unmatchedHandledRef.current = true;
    clearAddAccountSnapshot();
    if (!isAuthenticated) {
      captureWhenReady("google_login_failed", { status: null, detail: unmatched.detail });
      return;
    }
    captureWhenReady("google_login_failed", {
      status: null,
      detail: "redirect_revisit_signed_in",
      cause: unmatched.detail,
    });
    markFullPageNavigation();
    window.location.replace("/app");
  }, [unmatched, isLoading, isAuthenticated]);

  useEffect(() => {
    if (processedRef.current) return;
    processedRef.current = true;

    const fail = (detail: string, message: string, status: number | null = null) => {
      clearAddAccountSnapshot();
      captureWhenReady("google_login_failed", { status, detail });
      setError(message);
    };
    // Settled by the effect above once auth has loaded.
    const unmatchedReturn = (detail: string, message: string) => {
      setUnmatched({ detail, message });
    };

    const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    // The token must not linger in the address bar or history.
    window.history.replaceState(null, "", window.location.pathname);

    const stash = consumeGoogleRedirect();
    const oauthError = params.get("error");
    const token = params.get("access_token");

    if (oauthError) {
      const detail = `redirect_${oauthError}`;
      const message =
        oauthError === "access_denied"
          ? intl.formatMessage({ id: "auth.google.cancelled", defaultMessage: "Google sign-in was cancelled." })
          : intl.formatMessage({ id: "auth.google.sign_in_failed", defaultMessage: "Google sign-in failed. Please try again." });
      // With a stash this tab really started the sign-in: the error is theirs.
      if (stash) fail(detail, message);
      else unmatchedReturn(detail, message);
      return;
    }
    if (!token || !stash || stash.state !== params.get("state")) {
      unmatchedReturn(
        "redirect_invalid_state",
        intl.formatMessage({ id: "auth.google.not_completed", defaultMessage: "Google sign-in could not be completed. Please try again." }),
      );
      return;
    }

    (async () => {
      try {
        const response = await loginWithGoogle({
          token,
          visitor_id: readVisitorId() ?? undefined,
          next: stash.next ?? undefined,
          promo_code: peekPromoCode() ?? undefined,
          source: stash.source ?? undefined,
        });
        const snapshot = consumeAddAccountSnapshot();
        if (snapshot) {
          const stored = await storeAddedAccount();
          if (stored && exceedsAccountCap(snapshot.previousAccounts, stored)) {
            rollbackAddAccount(snapshot);
            setCapExceeded(true);
            setError(accountCapText(intl));
            return;
          }
        }
        markFullPageNavigation();
        window.location.replace(
          response.requires_welcome
            ? "/welcome"
            : (safeNextPath(stash.next) ?? "/app"),
        );
      } catch (err) {
        const failed = intl.formatMessage({ id: "auth.google.failed", defaultMessage: "Failed to authenticate with Google" });
        fail(
          err instanceof ApiError ? err.detail : String(err),
          err instanceof ApiError ? refusalText(err, intl, err.detail, failed) : failed,
          err instanceof ApiError ? err.status : null,
        );
      }
    })();
  }, [loginWithGoogle, intl]);

  const shownError =
    error ?? (unmatched && !isLoading && !isAuthenticated ? unmatched.message : null);

  return (
    <StatusFrame>
      <div className="w-full">
        {shownError === null ? (
          <div className="pa-status-box flex flex-col items-center gap-4">
            <Loader2 className="size-8 animate-spin text-spot-text" />
            <p
              className="text-sm text-muted-foreground"
              data-testid="google-login-status"
              data-state="loading"
            >
              {intl.formatMessage({ id: "auth.callback.signing_in", defaultMessage: "Signing you in with {provider}..." }, { provider: "Google" })}
            </p>
          </div>
        ) : (
          <Card data-testid="google-login-status" data-state="error">
            <CardHeader>
              <CardTitle className="text-xl font-semibold">
                {capExceeded
                  ? intl.formatMessage({ id: "auth.callback.cap_title", defaultMessage: "Too many accounts in this browser" })
                  : intl.formatMessage({ id: "auth.callback.failed_title", defaultMessage: "We couldn't finish signing you in" })}
              </CardTitle>
              <CardDescription>{shownError}</CardDescription>
            </CardHeader>
            <CardContent>
              <Button asChild variant="accent" className="h-12 w-full hover:bg-ink hover:text-background">
                <Link href={capExceeded ? "/app" : "/login"}>
                  {capExceeded
                    ? intl.formatMessage({ id: "auth.layout.back_to_app", defaultMessage: "Back to app" })
                    : intl.formatMessage({ id: "auth.callback.back_to_sign_in", defaultMessage: "Back to sign in" })}
                </Link>
              </Button>
            </CardContent>
          </Card>
        )}
      </div>
    </StatusFrame>
  );
}
