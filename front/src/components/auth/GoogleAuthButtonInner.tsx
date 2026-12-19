"use client";


import { useCallback, useRef } from "react";
import { GoogleOAuthProvider, useGoogleLogin, useGoogleOAuth } from "@react-oauth/google";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { useAuth } from "@/hooks/useAuth";
import { useCanAddAccount } from "@/hooks/useCanAddAccount";
import { useResetOnPageRestore } from "@/hooks/useResetOnPageRestore";
import { refusalText } from "@/lib/apiErrorText";
import { ApiError } from "@/services/api";
import { readVisitorId } from "@/lib/ab/cookie";
import { peekPromoCode } from "@/lib/promoCode";
import { googleRedirectFirst, startGoogleRedirect } from "@/lib/googleRedirect";
import type { TokenResponse } from "@/types/auth";

interface GoogleAuthButtonInnerProps {
  /** Asked on click, before anything starts: true stops it here (an app's built-in browser, `useInAppSignIn`). */
  onHold?: () => boolean;
  onStart?: () => void;
  onSuccess?: (response: TokenResponse) => void | Promise<void>;
  onError?: (error: string) => void;
  disabled?: boolean;
  clientId: string;
  next?: string | null;
  source?: string | null;
}

export function GoogleAuthButtonInner({
  clientId,
  ...props
}: GoogleAuthButtonInnerProps) {
  return (
    <GoogleOAuthProvider clientId={clientId}>
      <GoogleLoginButton clientId={clientId} {...props} />
    </GoogleOAuthProvider>
  );
}

function GoogleLoginButton({
  onHold,
  onStart,
  onSuccess,
  onError,
  disabled,
  next,
  source,
  clientId,
}: GoogleAuthButtonInnerProps) {
  const intl = useIntl();
  const { loginWithGoogle } = useAuth();
  const { scriptLoadedSuccessfully } = useGoogleOAuth();
  const canAddAccount = useCanAddAccount();
  const redirectedRef = useRef(false);

  const redirect = (detail: string) => {
    analytics.capture("google_login_redirect_fallback", { detail });
    redirectedRef.current = true;
    const addAccount =
      canAddAccount &&
      new URLSearchParams(window.location.search).get("addAccount") === "1";
    startGoogleRedirect(clientId, next ?? null, { addAccount, source });
  };

  // Back from Google restores this page from the bfcache with the form still
  // busy: end the attempt so Google, X and email work again.
  useResetOnPageRestore(
    useCallback(() => {
      if (!redirectedRef.current) return;
      redirectedRef.current = false;
      onError?.(
        intl.formatMessage({
          id: "auth.google.cancelled",
          defaultMessage: "Google sign-in was cancelled.",
        }),
      );
    }, [onError, intl]),
  );

  const login = useGoogleLogin({
    onSuccess: async (tokenResponse) => {
      try {
        const response = await loginWithGoogle({
          token: tokenResponse.access_token,
          visitor_id: readVisitorId() ?? undefined,
          next: next ?? undefined,
          // Only consulted on the new-user branch server-side; persisted there
          // so the promo survives if this browser's storage doesn't.
          promo_code: peekPromoCode() ?? undefined,
          source: source ?? undefined,
        });
        await onSuccess?.(response);
      } catch (error) {
        // Funnel visibility: a refused Google sign-in is only ever shown
        // inline, so without this event a broken flow is invisible in Analytics.
        analytics.capture("google_login_failed", {
          status: error instanceof ApiError ? error.status : null,
          detail: error instanceof ApiError ? error.detail : String(error),
        });
        const failed = intl.formatMessage({
          id: "auth.google.failed",
          defaultMessage: "Failed to authenticate with Google",
        });
        onError?.(error instanceof ApiError ? refusalText(error, intl, error.detail, failed) : failed);
      }
    },
    onError: () => {
      analytics.capture("google_login_failed", {
        status: null,
        detail: "oauth_error",
      });
      onError?.(
        intl.formatMessage({
          id: "auth.google.sign_in_failed",
          defaultMessage: "Google sign-in failed. Please try again.",
        }),
      );
    },
    onNonOAuthError: ({ type }) => {
      // iOS Safari (and any popup blocker) cannot open the GIS popup. Do the
      // same sign-in by full-page redirect instead of leaving a dead button.
      // popup_closed is the user's own choice and stays a cancel.
      if (type === "popup_failed_to_open") {
        redirect(type);
        return;
      }
      // Popup lifecycle failures do not reach onError. Forward them so the
      // parent form always leaves its loading state when the popup is closed.
      analytics.capture("google_login_failed", {
        status: null,
        detail: type,
      });
      onError?.(
        type === "popup_closed"
          ? intl.formatMessage({
              id: "auth.google.cancelled",
              defaultMessage: "Google sign-in was cancelled.",
            })
          : intl.formatMessage({
              id: "auth.google.could_not_open",
              defaultMessage: "Google sign-in could not be opened. Please try again.",
            })
      );
    },
  });

  return (
    <Button
      type="button"
      variant="outline"
      className="h-12 w-full gap-3 border-line2 bg-background text-[12.5px] hover:border-spot-text hover:bg-transparent hover:text-spot-text"
      onClick={() => {
        if (onHold?.()) return;
        onStart?.();
        // Android loses the popup: go by full-page redirect at once.
        if (googleRedirectFirst(window.navigator.userAgent)) redirect("android");
        // Google's script still loading, or blocked: login() would do nothing at all and the
        // form would stay busy for good. The full-page redirect needs no script.
        else if (!scriptLoadedSuccessfully) redirect("script_not_loaded");
        else login();
      }}
      disabled={disabled}
    >
      <img src="/icons/google-color.svg" alt="" className="size-5" />
      {intl.formatMessage({
        id: "auth.continue_with_google",
        defaultMessage: "Continue with Google",
      })}
    </Button>
  );
}
