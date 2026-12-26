"use client";

import { captureWhenReady } from "@/lib/analyticsReady";
import { Suspense, useEffect, useRef, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import {
  connectThreads,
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
import { CONNECT_TOASTS, connectFailedMessage } from "@/components/connectors/platformConnectConfig";
import { refusalText } from "@/lib/apiErrorText";
import { StatusFrame } from "@/components/auth/StatusFrame";

function ThreadsCallbackInner() {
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
    const payload = { type: "threads_oauth_callback", code, state, error };

    // Where this attempt ends: the page a same-tab launch left, else the
    // surface's home. Both are single-use reads.
    const leave = () => {
      const entryPoint = consumeOAuthEntryPoint();
      const fallback = entryPoint === "welcome" ? "/welcome" : "/settings/channels";
      return { entryPoint, returnPath: consumeOAuthReturnPath() ?? fallback };
    };

    // Meta always echoes `state`, so a code without one did not come from our
    // authorize URL — a crafted `?code=` link. Refused HERE, before the opener
    // relay and the channel claim below: this page is always the current bundle,
    // so the link never reaches a waiting drawer, stale or new (a tab loaded
    // before 2026-09-28 would post it bare and spend the server's per-user
    // marker). `threads.parseCallback` in the drawer refuses it too.
    if (!error && code && !state) {
      const { entryPoint, returnPath } = leave();
      captureWhenReady("oauth_connect_failed", {
        platform: "threads",
        entry_point: entryPoint,
        reason: "missing_state",
      });
      queueMicrotask(() => setStatus("error"));
      toast.error(
        intl.formatMessage({ id: "connectors.connect.missing_state", defaultMessage: "{platform} sign-in could not be verified. Please connect {platform} again." }, { platform: "Threads" }),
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
          platform: "threads",
          entry_point: entryPoint,
          reason: "denied",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(intl.formatMessage(CONNECT_TOASTS.denied));
        router.replace(returnPath);
        return;
      }

      // (A code without `state` was refused above; this narrows it.)
      if (!code || !state) {
        captureWhenReady("oauth_connect_failed", {
          platform: "threads",
          entry_point: entryPoint,
          reason: "no_callback_data",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(intl.formatMessage({ id: "accounts.linkedin_callback.no_code", defaultMessage: "No authorization code received" }));
        router.replace(returnPath);
        return;
      }

      // A callback can land here with no session at all: the redirect finished in
      // a browser or in-app WebView that never logged in (iOS
      // Safari arriving straight from threads.com), or the session was cleared
      // while the user was away at the provider. `apiRequest` then sends no
      // Authorization header and the exchange comes back 401 "Not authenticated"
      // — a burnt single-use code, a toast blaming Threads for a missing login,
      // and a reported crash. Ask for the sign-in instead of spending the code.
      if (!getAuthToken()) {
        // The one failure the backend never sees: no request is made.
        captureWhenReady("oauth_connect_failed", {
          platform: "threads",
          entry_point: entryPoint,
          reason: "no_session",
        });
        queueMicrotask(() => setStatus("error"));
        toast.error(intl.formatMessage({ id: "connectors.connect.no_session", defaultMessage: "Sign in to Postory, then connect {platform} again" }, { platform: "Threads" }));
        router.replace("/login");
        return;
      }

      connectThreads(code, state, entryPoint)
        .then((connection) => {
          // social_account_connected is fired server-side from POST /accounts/threads/callback.
          broadcastOAuthDone(payload.type, nonce, connection.id);
          toast.success(intl.formatMessage({ id: "accounts.threads_callback.connected", defaultMessage: "Threads connected! Analyzing your posts..." }));
          router.replace(returnPath);
        })
        .catch((err) => {
          const accountConflict = isSocialAccountConflictError(err);
          // A 4xx here is an explained refusal from Threads (stale authorization,
          // plan limit), not a bug — same rule the X and Bluesky callbacks apply.
          // console.error would report an expected outcome to product analytics as a crash.
          const expected = err instanceof ApiError && err.status < 500;
          if (!expected && !accountConflict) console.error("Threads connection failed:", err);
          // Same reasons the connect modal reports, so the funnel covers the
          // full-page callback too (it used to fail without a trace here).
          captureWhenReady("oauth_connect_failed", {
            platform: "threads",
            entry_point: entryPoint,
            reason: accountConflict ? "account_conflict" : "exchange_error",
            status: err instanceof ApiError ? err.status : undefined,
          });
          setStatus("error");
          // The auth code is single-use, so a failure here means restarting the
          // whole flow — show the server's reason (e.g. Meta unreachable) so the
          // user knows a retry is worth it instead of a flat "failed". Structured
          // details (detailData set, e.g. plan-limit 429) stay on the generic
          // message — the global limit handler already shows its own dialog.
          if (!accountConflict) {
            const failed = connectFailedMessage(intl, "Threads");
            toast.error(
              err instanceof ApiError && err.detail && !err.detailData
                ? refusalText(err, intl, err.detail, failed)
                : failed,
            );
          }
          router.replace(returnPath);
        });
    };

    // If opened as a popup from the connect modal, send the code back
    // to the opener window and let it handle the API call.
    if (window.opener) {
      window.opener.postMessage(payload, window.location.origin);
      window.close();
      return;
    }

    // Threads serves its authorize page with Cross-Origin-Opener-Policy:
    // same-origin, which puts this popup in a new browsing-context group and
    // makes `window.opener` null — so the branch above is skipped on a flow
    // that is working perfectly. Announce on the origin-scoped channel instead
    // (COOP does not touch BroadcastChannel) and let the waiting modal claim
    // the single-use code. The ordinary full-page redirect never waits.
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
              {intl.formatMessage({ id: "connectors.connect.connecting", defaultMessage: "Connecting your {platform} account..." }, { platform: "Threads" })}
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

export default function ThreadsCallbackPage() {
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
      <ThreadsCallbackInner />
    </Suspense>
  );
}
