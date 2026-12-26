"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useIntl, type MessageDescriptor } from "react-intl";
import { toast } from "sonner";

import { StatusFrame } from "@/components/auth/StatusFrame";
import { ConnectingFrame } from "@/components/connectors/ConnectingFrame";
import { CONNECT_TOASTS } from "@/components/connectors/platformConnectConfig";
import { captureWhenReady } from "@/lib/analyticsReady";
import { refusalText } from "@/lib/apiErrorText";
import { broadcastOAuthDone, claimOAuthCallback, readOAuthPopupNonce } from "@/lib/oauthConnectChannel";
import { ApiError, getAuthToken, isSocialAccountConflictError } from "@/services/api";
import { consumeOAuthEntryPoint, consumeOAuthReturnPath } from "@/services/connectors";
import type { ConnectorResponse } from "@/types/connector";

interface OAuthConnectCallbackProps {
  /** The callback's message type, the one its connect drawer listens for. */
  type: string;
  /** The network's id, for analytics. */
  network: string;
  /** Its name, as the page shows it. */
  platform: string;
  connect: (code: string, state: string, entryPoint?: string) => Promise<ConnectorResponse>;
  failed: MessageDescriptor;
  connected: MessageDescriptor;
}

/**
 * The OAuth landing TikTok, Pinterest, Mastodon, Discord and YouTube share. The
 * `code` is single-use: a popup leaves it to the drawer that opened it
 * (`window.opener`, else the channel's claim), and only a landing nobody claims
 * spends it here, once, then returns to the page the launch left. Each page
 * wraps it in its own Suspense boundary (`useSearchParams`).
 */
export function OAuthConnectCallback({ type, network, platform, connect, failed: failedMessage, connected }: OAuthConnectCallbackProps) {
  const intl = useIntl();
  const params = useSearchParams();
  const router = useRouter();
  const started = useRef(false);
  const [handedOff, setHandedOff] = useState(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const code = params.get("code");
    const state = params.get("state");
    const error = params.get("error");
    const payload = { type, code, state, error };
    const returnPath = consumeOAuthReturnPath();

    const finishHere = (nonce: string | null) => {
      const entry = consumeOAuthEntryPoint();
      const destination = returnPath || (entry === "welcome" ? "/welcome" : "/settings/channels");
      const failed = intl.formatMessage(failedMessage);
      const captureFailed = (reason: string, extra?: Record<string, unknown>) =>
        captureWhenReady("oauth_connect_failed", { platform: network, entry_point: entry, reason, ...extra });
      if (!code || !state || error) {
        // As the connect modal reports it: the backend never sees a denial.
        captureFailed(error ? "denied" : code ? "missing_state" : "no_callback_data");
        toast.error(error ? intl.formatMessage(CONNECT_TOASTS.denied) : failed);
        router.replace(destination);
        return;
      }
      if (!getAuthToken()) {
        // The one failure the backend never sees: no request is made.
        captureFailed("no_session");
        toast.error(failed);
        router.replace("/login");
        return;
      }
      void connect(code, state, entry).then((connection) => {
        broadcastOAuthDone(type, nonce, connection.id);
        toast.success(intl.formatMessage(connected));
      }).catch((err: unknown) => {
        const accountConflict = isSocialAccountConflictError(err);
        captureFailed(accountConflict ? "account_conflict" : "exchange_error", {
          status: err instanceof ApiError ? err.status : undefined,
        });
        // The conflict has its own dialog (SocialAccountConflictProvider).
        if (accountConflict) return;
        toast.error(err instanceof ApiError && err.status < 500 ? refusalText(err, intl, err.detail, failed) : failed);
      }).finally(() => router.replace(destination));
    };

    if (!error && code && !state) {
      finishHere(null);
      return;
    }
    const nonce = returnPath ? null : readOAuthPopupNonce(type);
    if (!returnPath && window.opener && !window.opener.closed) {
      window.opener.postMessage(payload, window.location.origin);
      window.close();
      return;
    }
    if (nonce) {
      void claimOAuthCallback({ kind: "callback", nonce, ...payload }).then((claimed) => {
        if (claimed) {
          // A popup its provider detached often cannot close itself: the text says it is done.
          setHandedOff(true);
          window.close();
        } else finishHere(nonce);
      });
    } else {
      finishHere(null);
    }
  }, [connect, connected, failedMessage, intl, network, params, router, type]);

  if (!handedOff) return <ConnectingFrame platform={platform} />;
  return (
    <StatusFrame>
      <p role="status" data-testid="oauth-callback-status" data-state="handed-off">
        {params.get("error")
          ? intl.formatMessage({ id: "accounts.linkedin_callback.close_window", defaultMessage: "You can close this window." })
          : intl.formatMessage({ id: "accounts.linkedin_callback.handed_off", defaultMessage: "Finishing in your Postory tab — you can close this window." })}
      </p>
    </StatusFrame>
  );
}
