"use client";

import { useEffect, useRef, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import { useIntl } from "react-intl";
import { Loader2 } from "lucide-react";
import { captureWhenReady } from "@/lib/analyticsReady";
import { PageBody } from "@/components/layout/PageBody";
import { PageHeader } from "@/components/layout/PageHeader";
import {
  connectThreads,
  consumeOAuthEntryPoint,
  consumeOAuthReturnPath,
} from "@/services/connectors";
import { ApiError, isSocialAccountConflictError } from "@/services/api";
import { toast } from "sonner";
import { CONNECT_TOASTS, connectFailedMessage } from "@/components/connectors/platformConnectConfig";
import { refusalText } from "@/lib/apiErrorText";

export default function ThreadsCallbackPage() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const intl = useIntl();
  const [status, setStatus] = useState<"loading" | "error">("loading");
  const processedRef = useRef(false);

  useEffect(() => {
    if (processedRef.current) return;
    processedRef.current = true;

    const code = searchParams.get("code");
    const state = searchParams.get("state");
    const error = searchParams.get("error");
    // The page a same-tab launch left (single-use), else /accounts. This page
    // never relays to an opener, so there is no relay to refuse ahead of.
    const entryPoint = consumeOAuthEntryPoint();
    const returnPath = consumeOAuthReturnPath() ?? "/settings/channels";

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

    if (!code) {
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

    // Same rule as /accounts/threads/callback: Meta always echoes `state`, so a
    // callback without one is a crafted link that would spend the pending
    // server marker (the backend's state-less fallback). Refuse it unsent.
    if (!state) {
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

    connectThreads(code, state, entryPoint)
      .then(() => {
        // social_account_connected is fired server-side from POST /accounts/threads/callback.
        toast.success(intl.formatMessage({ id: "accounts.threads_callback.connected", defaultMessage: "Threads connected! Analyzing your posts..." }));
        router.replace(returnPath);
      })
      .catch((err) => {
        const accountConflict = isSocialAccountConflictError(err);
        if (!accountConflict) console.error("Threads connection failed:", err);
        captureWhenReady("oauth_connect_failed", {
          platform: "threads",
          entry_point: entryPoint,
          reason: accountConflict ? "account_conflict" : "exchange_error",
          status: err instanceof ApiError ? err.status : undefined,
        });
        setStatus("error");
        // Same as /accounts/threads/callback: surface the server's reason so
        // a transient "Could not reach Threads" reads as retry-worthy.
        // Structured details (detailData set) keep the generic message.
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
  }, [searchParams, router, intl]);

  return (
    <PageBody width="narrow">
      <PageHeader title={intl.formatMessage({ id: "nav.channels", defaultMessage: "Channels" })} />
      <div className="flex flex-col items-center gap-4 py-24">
        {status === "loading" && (
          <>
            <Loader2 className="size-8 animate-spin text-muted-foreground" />
            <p className="text-sm text-muted-foreground">
              {intl.formatMessage({ id: "connectors.connect.connecting", defaultMessage: "Connecting your {platform} account..." }, { platform: "Threads" })}
            </p>
          </>
        )}
        {status === "error" && (
          <p className="text-sm text-block-text">
            {intl.formatMessage({ id: "accounts.linkedin_callback.error", defaultMessage: "Connection failed. Redirecting..." })}
          </p>
        )}
      </div>
    </PageBody>
  );
}
