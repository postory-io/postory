"use client";

import { captureWhenReady } from "@/lib/analyticsReady";
import { Suspense, useEffect, useRef, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";
import {
  connectLinkedIn,
  consumeOAuthEntryPoint,
  consumeOAuthReturnPath,
} from "@/services/connectors";
import {
  broadcastOAuthDone,
  claimOAuthCallback,
  readOAuthPopupNonce,
} from "@/lib/oauthConnectChannel";
import { ApiError, getAuthToken, isSocialAccountConflictError } from "@/services/api";
import { toast } from "sonner";
import { refusalText } from "@/lib/apiErrorText";
import { StatusFrame } from "@/components/auth/StatusFrame";

const MSG_TYPE = "linkedin_oauth_callback";

/**
 * LinkedIn Personal's OAuth landing, the same one-shot handoff as X's,
 * Threads' and Bluesky's: a popup relays the code to the drawer that opened it
 * (`window.opener`, else the origin's BroadcastChannel claim when the provider's
 * COOP cut the opener); a full-page landing spends the code itself, once, and
 * returns to the page the launch left.
 */
function LinkedInCallbackInner() {
  const intl = useIntl();
  const searchParams = useSearchParams();
  const router = useRouter();
  const [status, setStatus] = useState<"loading" | "error" | "handed-off">("loading");
  const processedRef = useRef(false);

  useEffect(() => {
    if (processedRef.current) return;
    processedRef.current = true;

    const code = searchParams.get("code");
    // Forwarded so the server binds the callback to its starter (single-use,
    // owner-bound), and required here: a callback without it is refused first.
    const state = searchParams.get("state");
    const error = searchParams.get("error");
    const payload = { type: MSG_TYPE, code, state, error };

    // Where this attempt ends: the page a same-tab launch left, else the
    // surface's home. Both are single-use reads.
    const leave = () => {
      const entryPoint = consumeOAuthEntryPoint();
      const fallback = entryPoint === "welcome" ? "/welcome" : "/settings/channels";
      return { entryPoint, returnPath: consumeOAuthReturnPath() ?? fallback };
    };

    // LinkedIn always echoes `state`, so a code without one did not come from
    // our authorize URL — a crafted `?code=` link. Refused before the opener
    // relay and the channel claim, so it never reaches a waiting drawer.
    if (!error && code && !state) {
      const { entryPoint, returnPath } = leave();
      captureWhenReady("oauth_connect_failed", {
        platform: "linkedin",
        entry_point: entryPoint,
        reason: "missing_state",
      });
      queueMicrotask(() => setStatus("error"));
      toast.error(
        intl.formatMessage({
          id: "accounts.linkedin_callback.unverified",
          defaultMessage: "LinkedIn sign-in could not be verified. Please connect LinkedIn again.",
        }),
      );
      router.replace(returnPath);
      return;
    }

    // `nonce` is the marker this popup read, if any: when we end up spending
    // the code ourselves, that is who still needs telling it is done.
    const finishHere = (nonce: string | null) => {
      const { entryPoint, returnPath } = leave();

      if (error) {
        // As the connect modal reports it: the backend never sees a denial.
        captureWhenReady("oauth_connect_failed", {
          platform: "linkedin",
          entry_point: entryPoint,
          reason: "denied",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(
          intl.formatMessage({ id: "connectors.connect.denied", defaultMessage: "Authorization was denied" }),
        );
        router.replace(returnPath);
        return;
      }

      if (!code || !state) {
        captureWhenReady("oauth_connect_failed", {
          platform: "linkedin",
          entry_point: entryPoint,
          reason: "no_callback_data",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(
          intl.formatMessage({
            id: "accounts.linkedin_callback.no_code",
            defaultMessage: "No authorization code received",
          }),
        );
        router.replace(returnPath);
        return;
      }

      // No session in this browser (the redirect finished in a WebView that
      // never logged in, or the session was cleared meanwhile): ask for the
      // sign-in instead of burning the single-use code on a 401.
      if (!getAuthToken()) {
        captureWhenReady("oauth_connect_failed", {
          platform: "linkedin",
          entry_point: entryPoint,
          reason: "no_session",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(
          intl.formatMessage({
            id: "accounts.linkedin_callback.no_session",
            defaultMessage: "Sign in to Postory, then connect LinkedIn again",
          }),
        );
        router.replace("/login");
        return;
      }

      connectLinkedIn(code, state, entryPoint)
        .then((connection) => {
          // social_account_connected is fired server-side from POST /accounts/linkedin/callback.
          broadcastOAuthDone(payload.type, nonce, connection.id);
          toast.success(
            intl.formatMessage({
              id: "accounts.linkedin_callback.connected",
              defaultMessage: "LinkedIn Personal connected",
            }),
          );
          router.replace(returnPath);
        })
        .catch((err) => {
          const accountConflict = isSocialAccountConflictError(err);
          // A 4xx is an explained refusal (stale authorization, plan limit),
          // not a bug: console.error would report it to product analytics as a crash.
          const expected = err instanceof ApiError && err.status < 500;
          if (!expected && !accountConflict) console.error("LinkedIn connection failed:", err);
          captureWhenReady("oauth_connect_failed", {
            platform: "linkedin",
            entry_point: entryPoint,
            reason: accountConflict ? "account_conflict" : "exchange_error",
            status: err instanceof ApiError ? err.status : undefined,
          });
          setStatus("error");
          // The code is single-use: show the server's reason so the user knows
          // whether a retry is worth it. Structured details (a plan-limit 429)
          // keep the generic line — the global limit handler shows its dialog.
          if (!accountConflict) {
            const failed = intl.formatMessage({
              id: "accounts.linkedin_callback.failed",
              defaultMessage: "Failed to connect LinkedIn",
            });
            toast.error(
              err instanceof ApiError && err.detail && !err.detailData
                ? refusalText(err, intl, err.detail, failed)
                : failed,
            );
          }
          router.replace(returnPath);
        });
    };

    // Opened as a popup from the connect drawer: hand the code to the opener
    // and let it make the API call.
    if (window.opener) {
      window.opener.postMessage(payload, window.location.origin);
      window.close();
      return;
    }

    // No opener: either the ordinary full-page redirect, or a popup the
    // provider's COOP detached. The latter announces on the origin-scoped
    // channel and lets the waiting drawer claim the single-use code.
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
      // The opener owns the exchange — spending the code here too would burn it.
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
              <FormattedMessage
                id="accounts.linkedin_callback.connecting"
                defaultMessage="Connecting your LinkedIn channel..."
              />
            </p>
          </>
        )}
        {status === "error" && (
          <p
            className="text-sm text-block-text"
            data-testid="oauth-callback-status"
            data-state={status}
          >
            <FormattedMessage
              id="accounts.linkedin_callback.error"
              defaultMessage="Connection failed. Redirecting..."
            />
          </p>
        )}
        {status === "handed-off" && (
          <p
            className="text-sm text-muted-foreground"
            data-testid="oauth-callback-status"
            data-state={status}
          >
            {searchParams.get("error") ? (
              <FormattedMessage
                id="accounts.linkedin_callback.close_window"
                defaultMessage="You can close this window."
              />
            ) : (
              <FormattedMessage
                id="accounts.linkedin_callback.handed_off"
                defaultMessage="Finishing in your Postory tab — you can close this window."
              />
            )}
          </p>
        )}
      </div>
    </StatusFrame>
  );
}

export default function LinkedInCallbackPage() {
  // useSearchParams() needs a Suspense boundary outside (protected)'s layout,
  // or `next build` fails prerender.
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
      <LinkedInCallbackInner />
    </Suspense>
  );
}
