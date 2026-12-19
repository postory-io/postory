"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";

import { authErrorMessage } from "@/components/auth/authErrorMessage";
import { useAuth } from "@/hooks/useAuth";
import { useNetworks } from "@/contexts/NetworksContext";
import { isEmailNotVerified } from "@/services/apiError";
import { resendVerification } from "@/services/auth";
import { CONNECTORS_CHANGED_EVENT } from "@/services/connectors";
import { getHomeAttention } from "@/services/home";
import type { HomeAttentionRead } from "@/types/home";

import { attentionItems, type AttentionItem } from "./attentionItems";
import { useDashboardIntl } from "./useDashboardIntl";

export type ResendState = "idle" | "sending" | "sent" | "error";

export interface AttentionState {
  items: AttentionItem[];
  /** The first read answered (or there is nothing to read: no user, unverified). */
  ready: boolean;
  /** The read failed and nothing is on screen from an earlier one. */
  failed: boolean;
  refresh: () => void;
  resendState: ResendState;
  resendError: string | null;
  resend: () => Promise<void>;
}

/**
 * The start page's "needs attention" rows: one read of `GET /api/home/attention`,
 * again when the tab regains focus (an account reconnected in another tab) and
 * on `CONNECTORS_CHANGED_EVENT` (an account reconnected or reactivated here,
 * e.g. by a slot buy).
 * An unverified user is refused that read (401 `email_not_verified`): they get
 * the front's own email row and nothing is fetched, as the dashboard did.
 */
export function useAttention(): AttentionState {
  const t = useDashboardIntl();
  const intl = useIntl();
  const { user } = useAuth();
  const verified = user?.is_email_verified === true;

  const [data, setData] = useState<HomeAttentionRead | null>(null);
  const [settled, setSettled] = useState(false);
  const [failed, setFailed] = useState(false);
  const reqIdRef = useRef(0);

  const refresh = useCallback(() => {
    const reqId = ++reqIdRef.current;
    getHomeAttention()
      .then((next) => {
        if (reqIdRef.current !== reqId) return;
        setData(next);
        setFailed(false);
      })
      .catch((err) => {
        if (reqIdRef.current !== reqId) return;
        // Unverified after all (this copy of the user is stale): no data, the
        // email row stands in for it. Any other failure apiRequest reported.
        if (!isEmailNotVerified(err)) setFailed(true);
      })
      .finally(() => {
        if (reqIdRef.current === reqId) setSettled(true);
      });
  }, []);

  useEffect(() => {
    if (!verified) return;
    refresh();
    const reread = () => refresh();
    window.addEventListener("focus", reread);
    window.addEventListener(CONNECTORS_CHANGED_EVENT, reread);
    return () => {
      window.removeEventListener("focus", reread);
      window.removeEventListener(CONNECTORS_CHANGED_EVENT, reread);
    };
  }, [verified, refresh]);

  const [resendState, setResendState] = useState<ResendState>("idle");
  const [resendError, setResendError] = useState<string | null>(null);
  const resend = useCallback(async () => {
    if (!user) return;
    setResendState("sending");
    setResendError(null);
    try {
      await resendVerification(user.email);
      setResendState("sent");
    } catch (err) {
      setResendState("error");
      setResendError(
        authErrorMessage(
          intl,
          err,
          t("verification.error", "Failed to send verification email. Please try again."),
        ),
      );
    }
  }, [user, intl, t]);

  // A handle's prefix is the catalog's (a Facebook Page is named bare): re-render when it lands.
  useNetworks();
  const items = user
    ? attentionItems(
        verified ? data : null,
        { emailUnverified: !verified, emailBounced: user.email_bounced && user.can_change_email },
        t,
      )
    : [];
  return {
    items,
    ready: !!user && (!verified || settled),
    failed: verified && failed && !data,
    refresh,
    resendState,
    resendError,
    resend,
  };
}
