"use client";

/**
 * Bluesky OAuth callback — intentionally OUTSIDE the (protected) layout.
 *
 * AT Protocol localhost clients must use redirect_uri on http://127.0.0.1
 * (not "localhost"). The app is usually open on http://localhost:5550, which
 * is a different browser origin — localStorage auth_token does not carry over.
 * Landing under (protected) therefore looked "logged out" and bounced to /login.
 *
 * This public page either:
 * 1. postMessages the code back to the opener popup (cross-origin-safe), or
 * 2. rewrites 127.0.0.1 → localhost and completes the connect with the real session.
 */

import { useEffect, useRef, useState, Suspense } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { captureWhenReady } from "@/lib/analyticsReady";
import { connectBluesky, consumeOAuthEntryPoint } from "@/services/connectors";
import {
  broadcastOAuthDone,
  claimOAuthCallback,
  oauthPeerOrigins,
  readOAuthPopupNonce,
} from "@/lib/oauthConnectChannel";
import { ApiError, getAuthToken, isSocialAccountConflictError } from "@/services/api";
import { toast } from "sonner";
import { CONNECT_TOASTS, connectFailedMessage } from "@/components/connectors/platformConnectConfig";
import { refusalText } from "@/lib/apiErrorText";
import { StatusFrame } from "@/components/auth/StatusFrame";

const MSG_TYPE = "bluesky_oauth_callback";

function BlueskyCallbackInner() {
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
    const iss = searchParams.get("iss");
    const error = searchParams.get("error");
    const payload = { type: MSG_TYPE, code, state, iss, error };

    // Popup flow: opener is often on localhost while we are on 127.0.0.1.
    // postMessage with a single location.origin would be dropped — notify all
    // plausible local origins.
    if (window.opener && !window.opener.closed) {
      for (const origin of oauthPeerOrigins()) {
        try {
          window.opener.postMessage(payload, origin);
        } catch {
          // Cross-origin or closed — try next.
        }
      }
      // Give the parent a tick to receive the message before we disappear.
      setTimeout(() => {
        try {
          window.close();
        } catch {
          /* ignore */
        }
        // If the browser blocks window.close(), land on accounts on localhost.
        const fallback = new URL("/settings/channels", window.location.href);
        if (fallback.hostname === "127.0.0.1") fallback.hostname = "localhost";
        window.location.replace(fallback.toString());
      }, 100);
      return;
    }

    // Full-page flow: hop 127.0.0.1 → localhost so auth_token is visible.
    // This runs BEFORE the channel handshake on purpose — on the loopback IP we
    // are a different origin, so neither localStorage nor a BroadcastChannel
    // reaches the tab that opened us. The hop re-runs this effect on localhost,
    // where both work.
    if (window.location.hostname === "127.0.0.1") {
      const url = new URL(window.location.href);
      url.hostname = "localhost";
      window.location.replace(url.toString());
      return;
    }

    // `nonce` is the marker this popup read, if any: when we end up spending
    // the code ourselves, that is who still needs telling it is done.
    const finishHere = (nonce: string | null) => {
      const entryPoint = consumeOAuthEntryPoint();
      const returnPath = entryPoint === "welcome" ? "/welcome" : "/settings/channels";

      if (error) {
        // As the connect modal reports it: the backend never sees a denial.
        captureWhenReady("oauth_connect_failed", {
          platform: "bluesky",
          entry_point: entryPoint,
          reason: "denied",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(intl.formatMessage(CONNECT_TOASTS.denied));
        router.replace(returnPath);
        return;
      }

      if (!code || !state) {
        captureWhenReady("oauth_connect_failed", {
          platform: "bluesky",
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
      // blaming Bluesky for a missing login. Ask for the sign-in instead of spending the code.
      if (!getAuthToken()) {
        // The backend never sees this either: no request is made.
        captureWhenReady("oauth_connect_failed", {
          platform: "bluesky",
          entry_point: entryPoint,
          reason: "no_session",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(intl.formatMessage({ id: "connectors.connect.no_session", defaultMessage: "Sign in to Postory, then connect {platform} again" }, { platform: "Bluesky" }));
        router.replace("/login");
        return;
      }

      connectBluesky(code, state, iss ?? undefined, entryPoint)
        .then((connection) => {
          broadcastOAuthDone(MSG_TYPE, nonce, connection.id);
          toast.success(intl.formatMessage({ id: "accounts.bluesky_callback.connected", defaultMessage: "Bluesky connected! Analyzing your posts..." }));
          router.replace(returnPath);
        })
        .catch((err) => {
          const accountConflict = isSocialAccountConflictError(err);
          const expected = err instanceof ApiError && err.status < 500;
          if (!expected && !accountConflict) console.error("Bluesky connection failed:", err);
          captureWhenReady("oauth_connect_failed", {
            platform: "bluesky",
            entry_point: entryPoint,
            reason: accountConflict ? "account_conflict" : "exchange_error",
            status: err instanceof ApiError ? err.status : undefined,
          });
          setStatus("error");
          if (!accountConflict) {
            const failed = connectFailedMessage(intl, "Bluesky");
            toast.error(expected ? refusalText(err, intl, err.detail, failed) : failed);
          }
          router.replace(returnPath);
        });
    };

    // The authorization server sends Cross-Origin-Opener-Policy: same-origin,
    // which detaches this popup's opener — the branch above is skipped even
    // when the flow is working. BroadcastChannel is origin-scoped rather than
    // browsing-context-scoped, so it still reaches the waiting modal, which
    // claims the single-use code. A plain full-page redirect never waits.
    const nonce = readOAuthPopupNonce(MSG_TYPE);
    if (!nonce) {
      finishHere(null);
      return;
    }

    void claimOAuthCallback({ kind: "callback", nonce, ...payload }).then((claimed) => {
      if (!claimed) {
        finishHere(nonce);
        return;
      }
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
              {intl.formatMessage({ id: "connectors.connect.connecting", defaultMessage: "Connecting your {platform} account..." }, { platform: "Bluesky" })}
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

export default function BlueskyCallbackPage() {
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
      <BlueskyCallbackInner />
    </Suspense>
  );
}
