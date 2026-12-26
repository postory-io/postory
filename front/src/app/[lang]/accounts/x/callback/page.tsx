"use client";

import { captureWhenReady } from "@/lib/analyticsReady";
import { Suspense, useEffect, useRef, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { connectX, consumeOAuthEntryPoint, consumeOAuthReturnPath } from "@/services/connectors";
import {
  broadcastOAuthDone,
  claimOAuthCallback,
  readOAuthPopupNonce,
} from "@/lib/oauthConnectChannel";
import { ApiError, getAuthToken, isSocialAccountConflictError } from "@/services/api";
import { toast } from "sonner";
import { CONNECT_TOASTS, connectFailedMessage } from "@/components/connectors/platformConnectConfig";
import { refusalText } from "@/lib/apiErrorText";
import { StatusFrame } from "@/components/auth/StatusFrame";

function XCallbackInner() {
  const intl = useIntl();
  const searchParams = useSearchParams();
  const router = useRouter();
  const [status, setStatus] = useState<"loading" | "error" | "handed-off">("loading");
  const processedRef = useRef(false);

  useEffect(() => {
    if (processedRef.current) return;
    processedRef.current = true;

    const code = searchParams.get("code");
    const state = searchParams.get("state");
    const error = searchParams.get("error");
    const payload = { type: "x_oauth_callback", code, state, error };

    // `nonce` is the marker this popup read, if any: when we end up spending
    // the code ourselves, that is who still needs telling it is done.
    const finishHere = (nonce: string | null) => {
      const entryPoint = consumeOAuthEntryPoint();
      // The page a same-tab launch left (single-use), else the surface's home.
      const returnPath =
        consumeOAuthReturnPath() ?? (entryPoint === "welcome" ? "/welcome" : "/settings/channels");

      if (error) {
        // As the connect modal reports it: the backend never sees a denial.
        captureWhenReady("oauth_connect_failed", {
          platform: "x",
          entry_point: entryPoint,
          reason: "denied",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(intl.formatMessage(CONNECT_TOASTS.denied));
        router.replace(returnPath);
        return;
      }

      if (!code || !state) {
        // X redirected back with neither a code nor an `error` — the denial
        // path above already caught the expected refusal, so this is X or our
        // redirect config misbehaving. No request is made, so the backend cannot
        // see it; the user just cannot connect X at all.
        captureWhenReady("$exception", {
          $exception_type: "OAuthCallbackMissingData",
          $exception_message: "X OAuth callback returned neither code nor error",
          $exception_source: "frontend",
          source: "frontend",
          error_origin: "oauth_connect",
          platform: "x",
          param_keys: Array.from(searchParams.keys()),
        });
        captureWhenReady("oauth_connect_failed", {
          platform: "x",
          entry_point: entryPoint,
          reason: code ? "missing_state" : "no_callback_data",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(intl.formatMessage(CONNECT_TOASTS.noData));
        router.replace(returnPath);
        return;
      }

      // No session: the redirect finished in a browser or in-app WebView that
      // never logged in, or the session was cleared while the user was away at
      // the provider. The exchange would go out with no Authorization header and
      // come back 401 "Not authenticated" — a burnt single-use code and a toast
      // blaming X for a missing login. Ask for the sign-in instead of spending the code.
      if (!getAuthToken()) {
        // The one failure the backend never sees: no request is made.
        captureWhenReady("oauth_connect_failed", {
          platform: "x",
          entry_point: entryPoint,
          reason: "no_session",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(intl.formatMessage({ id: "connectors.connect.no_session", defaultMessage: "Sign in to Postory, then connect {platform} again" }, { platform: "X" }));
        router.replace("/login");
        return;
      }

      connectX(code, state, entryPoint)
        .then((connection) => {
          // social_account_connected is fired server-side from POST /accounts/x/callback.
          broadcastOAuthDone(payload.type, nonce, connection.id);
          // A same-tab X reauth never reaches its in-page `onConnected` (XReauthDialogs),
          // so its "retry your action" message is said here, on the way back.
          toast.success(
            entryPoint === "x_reauth"
              ? intl.formatMessage({ id: "accounts.x_callback.reconnected", defaultMessage: "X reconnected — you can retry your action now." })
              : intl.formatMessage({ id: "accounts.x_callback.connected", defaultMessage: "X connected! Analyzing your tweets..." }),
          );
          router.replace(returnPath);
        })
        .catch((err) => {
          const accountConflict = isSocialAccountConflictError(err);
          // A 4xx here is an explained refusal from X (suspended account, stale
          // authorization) — show its message and don't console.error it, which
          // would report an expected outcome to product analytics as a crash.
          const expected = err instanceof ApiError && err.status < 500;
          if (!expected && !accountConflict) console.error("X connection failed:", err);
          // Same reasons the connect modal reports, so the funnel covers the
          // full-page callback too (it used to fail without a trace here).
          captureWhenReady("oauth_connect_failed", {
            platform: "x",
            entry_point: entryPoint,
            reason: accountConflict ? "account_conflict" : "exchange_error",
            status: err instanceof ApiError ? err.status : undefined,
          });
          setStatus("error");
          if (!accountConflict) {
            const failed = connectFailedMessage(intl, "X");
            toast.error(expected ? refusalText(err, intl, err.detail, failed) : failed);
          }
          router.replace(returnPath);
        });
    };

    // If opened as a popup from the connect modal, send params back.
    if (window.opener) {
      window.opener.postMessage(payload, window.location.origin);
      window.close();
      return;
    }

    // X serves its authorize page with Cross-Origin-Opener-Policy: same-origin,
    // which puts this popup in a new browsing-context group and makes
    // `window.opener` null — so the branch above is skipped on a flow that is
    // working perfectly. Announce on the origin-scoped channel instead (COOP
    // does not touch BroadcastChannel) and let the waiting modal claim the
    // single-use code. Only worth waiting for when a popup connect really is
    // running; the ordinary full-page redirect finishes with no delay at all.
    const nonce = readOAuthPopupNonce(payload.type);
    if (!nonce) {
      finishHere(null);
      return;
    }

    void claimOAuthCallback({ kind: "callback", nonce, ...payload }).then((claimed) => {
      if (!claimed) {
        finishHere(nonce);
        return;
      }
      // The opener owns the exchange. Spending the code here as well would burn
      // it and fail the connect that is already succeeding over there.
      setStatus("handed-off");
      try {
        window.close();
      } catch {
        /* a COOP popup is usually not script-closable — the copy covers it */
      }
    });
  }, [searchParams, router, intl]);

  return (
    <StatusFrame>
      <div className="pa-status-box flex flex-col items-center gap-4">
        {status === "loading" && (
          <>
            <Loader2 className="size-8 animate-spin text-spot-text" />
            <p
              className="text-sm text-muted-foreground"
              data-testid="oauth-callback-status"
              data-state={status}
            >
              {intl.formatMessage({ id: "connectors.connect.connecting", defaultMessage: "Connecting your {platform} account..." }, { platform: "X" })}
            </p>
          </>
        )}
        {status === "error" && (
          <p
            className="text-sm text-block-text"
            data-testid="oauth-callback-status"
            data-state={status}
          >
            {intl.formatMessage({ id: "accounts.linkedin_callback.error", defaultMessage: "Connection failed. Redirecting..." })}
          </p>
        )}
        {/* This window is a COOP-detached popup: window.close() usually will not
            work from here, so the user needs to be told they are done. */}
        {status === "handed-off" && (
          <p
            className="text-sm text-muted-foreground"
            data-testid="oauth-callback-status"
            data-state={status}
          >
            {searchParams.get("error")
              ? intl.formatMessage({ id: "accounts.linkedin_callback.close_window", defaultMessage: "You can close this window." })
              : intl.formatMessage({ id: "accounts.linkedin_callback.handed_off", defaultMessage: "Finishing in your Postory tab — you can close this window." })}
          </p>
        )}
      </div>
    </StatusFrame>
  );
}

export default function XCallbackPage() {
  // useSearchParams() needs a Suspense boundary now that this page lives
  // outside (protected)'s layout — without one, `next build` fails prerender.
  return (
    <Suspense
      fallback={
        <StatusFrame>
          <div className="pa-status-box flex justify-center">
            <Loader2 className="size-8 animate-spin text-spot-text" />
          </div>
        </StatusFrame>
      }
    >
      <XCallbackInner />
    </Suspense>
  );
}
