"use client";

import { Suspense, useEffect, useRef } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { ConnectingFrame } from "@/components/connectors/ConnectingFrame";
import { broadcastOAuthDone, claimOAuthCallback, readOAuthPopupNonce } from "@/lib/oauthConnectChannel";
import { refusalText } from "@/lib/apiErrorText";
import { ApiError, getAuthToken } from "@/services/api";
import { consumeOAuthEntryPoint, consumeOAuthReturnPath } from "@/services/connectors";
import { connectPinterest } from "@/services/pinterest";

function PinterestCallback() {
  const intl = useIntl();
  const params = useSearchParams();
  const router = useRouter();
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const code = params.get("code");
    const state = params.get("state");
    const error = params.get("error");
    const payload = { type: "pinterest_oauth_callback", code, state, error };
    const returnPath = consumeOAuthReturnPath();

    const finishHere = (nonce: string | null) => {
      const entry = consumeOAuthEntryPoint();
      const destination = returnPath || (entry === "welcome" ? "/welcome" : "/settings/channels");
      const failed = intl.formatMessage({ id: "connectors.pinterest.failed", defaultMessage: "Pinterest was not connected. Try connecting again." });
      if (!code || !state || error) {
        toast.error(failed);
        router.replace(destination);
        return;
      }
      if (!getAuthToken()) {
        toast.error(failed);
        router.replace("/login");
        return;
      }
      void connectPinterest(code, state, entry).then(() => {
        broadcastOAuthDone(payload.type, nonce);
        toast.success(intl.formatMessage({ id: "connectors.pinterest.connected", defaultMessage: "Pinterest connected." }));
      }).catch((err: unknown) => {
        toast.error(err instanceof ApiError && err.status < 500 ? refusalText(err, intl, err.detail, failed) : failed);
      }).finally(() => router.replace(destination));
    };

    if (!error && code && !state) {
      finishHere(null);
      return;
    }
    const nonce = returnPath ? null : readOAuthPopupNonce(payload.type);
    if (!returnPath && window.opener && !window.opener.closed) {
      window.opener.postMessage(payload, window.location.origin);
      window.close();
      return;
    }
    if (nonce) {
      void claimOAuthCallback({ kind: "callback", nonce, ...payload }).then((claimed) => {
        if (claimed) window.close();
        else finishHere(nonce);
      });
    } else {
      finishHere(null);
    }
  }, [intl, params, router]);
  return <ConnectingFrame platform="Pinterest" />;
}

export default function PinterestCallbackPage() {
  return <Suspense fallback={<ConnectingFrame platform="Pinterest" />}><PinterestCallback /></Suspense>;
}
