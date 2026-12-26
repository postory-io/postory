"use client";

import { useCallback, type RefObject } from "react";
import { useIntl } from "react-intl";
import { useRouter } from "next/navigation";
import analytics from "@/lib/analytics";
import { toast } from "sonner";
import { refusalText } from "@/lib/apiErrorText";
import { listConnectors, notifyConnectorsChanged } from "@/services/connectors";
import { ApiError, isSocialAccountConflictError } from "@/services/api";
import {
  CONNECT_TOASTS,
  connectFailedMessage,
  type PlatformConnectConfig,
} from "@/components/connectors/platformConnectConfig";
import type { ConnectLaunch } from "@/components/connectors/connectLaunch";
import { useOAuthCallbackChannels } from "@/components/connectors/useOAuthCallbackChannels";
import type { ConnectPhase } from "@/components/connectors/usePlatformConnect";
import {
  clearOAuthPopupMarker,
  type OAuthCallbackBroadcast,
  type OAuthDoneBroadcast,
} from "@/lib/oauthConnectChannel";
import type { ConnectorResponse } from "@/types/connector";

// Cross-instance guard: OAuth codes/verifiers are single-use, so if two modals
// for the same platform are mounted (or React StrictMode double-fires), only
// the first message handler should run the exchange. Keyed by message type and
// cleared once the attempt settles so the user can retry after a denial.
export const answersInFlight = new Set<string>();
const inFlight = answersInFlight;

/** The attempt's state the drawer's controller owns and the answer settles. */
export interface ConnectAnswerRefs {
  /** The provider answered — the attempt is settled, a lapsing deadline is no stall. */
  settledRef: RefObject<boolean>;
  /** Answers already handled: the `code` is single-use. */
  handledRef: RefObject<Set<string>>;
  /** Binds a broadcast callback to this attempt. */
  nonceRef: RefObject<string | null>;
  phaseRef: RefObject<ConnectPhase>;
  launchRef: RefObject<ConnectLaunch | null>;
}

interface UseConnectAnswerOptions {
  config: PlatformConnectConfig;
  /** The network connected (a connection's `platform`). */
  network: string;
  entryPoint?: string;
  onConnected?: (connection: ConnectorResponse) => void;
  onOpenChange: (open: boolean) => void;
  goPhase: (next: ConnectPhase) => void;
  track: (event: string, extra?: Record<string, unknown>) => void;
  refs: ConnectAnswerRefs;
}

/**
 * The connect drawer's answer: the provider's callback a popup relays (opener
 * postMessage or the BroadcastChannel claim), or a popup that spent the code
 * itself — each settles the attempt `usePlatformConnect` launched.
 */
export function useConnectAnswer({
  config,
  network,
  entryPoint,
  onConnected,
  onOpenChange,
  goPhase,
  track,
  refs: { settledRef, handledRef, nonceRef, phaseRef, launchRef },
}: UseConnectAnswerOptions): void {
  const intl = useIntl();
  const router = useRouter();

  /**
   * Handle one authorization answer, from whichever channel carried it.
   *
   * Dropping a duplicate is not a nicety: the `code` is single-use, so a second
   * exchange fails at the provider and the user is told a connect that already
   * worked has failed.
   */
  const handleCallbackData = useCallback(
    async (data: Record<string, unknown>) => {
      if (data?.type !== config.messageType) return;
      const key = [config.messageType, data.code, data.state, data.error].join("|");
      if (handledRef.current.has(key)) return;
      handledRef.current.add(key);
      if (inFlight.has(config.messageType)) return;
      // A flow its own callback page finishes (Meta's) takes no relayed answer.
      if (!config.parseCallback) return;
      const result = config.parseCallback(data, entryPoint);
      // A relayed Threads callback without state is a crafted `?code=` link (the
      // callback page refuses it first; defence in depth). Not this attempt's
      // answer: leave marker, phase and stall clock to the genuine one.
      if (!result.ok && result.reason === "missing_state") {
        track("oauth_connect_failed", { reason: "missing_state" });
        toast.error(
          intl.formatMessage(
            {
              id: "connectors.connect.missing_state",
              defaultMessage:
                "{platform} sign-in could not be verified. Please connect {platform} again.",
            },
            { platform: config.label },
          ),
        );
        return;
      }
      inFlight.add(config.messageType);
      settledRef.current = true;
      // The popup has answered; a later callback page must not wait on us.
      clearOAuthPopupMarker(config.messageType);

      try {
        if (!result.ok) {
          // The provider came back with neither an `error` nor a code/state.
          // No request is ever made, so the backend cannot see this one — and the
          // user simply cannot connect. A genuine user denial takes the `denied`
          // path and stays silent, so this branch carries no expected traffic.
          if (!result.denied) {
            analytics.capture("$exception", {
              $exception_type: "OAuthCallbackMissingData",
              $exception_message: "OAuth callback returned neither code nor error",
              $exception_source: "frontend",
              source: "frontend",
              error_origin: "oauth_connect",
              platform: network,
              entry_point: entryPoint,
              payload_keys: Object.keys(data ?? {}),
            });
          }
          track("oauth_connect_failed", { reason: result.denied ? "denied" : "no_callback_data" });
          toast.error(intl.formatMessage(result.denied ? CONNECT_TOASTS.denied : CONNECT_TOASTS.noData));
          // Nothing was connected, so a later answer for this attempt (the user
          // retrying from the same popup) must still be allowed to settle it.
          settledRef.current = false;
          goPhase("idle");
          return;
        }
        const connection = await result.connect();
        track("oauth_connect_completed");
        goPhase("idle");
        onOpenChange(false);
        if (onConnected) {
          onConnected(connection);
        } else {
          router.replace("/settings/channels");
        }
      } catch (err) {
        if (isSocialAccountConflictError(err)) {
          track("oauth_connect_failed", { reason: "account_conflict" });
          goPhase("idle");
          return;
        }
        // A 4xx is an explained refusal from the platform (suspended account,
        // stale authorization) — show its message and don't console.error it,
        // which would report an expected outcome to product analytics as a crash.
        const expected = err instanceof ApiError && err.status < 500;
        if (!expected) console.error(`${config.label} connection failed:`, err);
        track("oauth_connect_failed", {
          reason: "exchange_error",
          status: err instanceof ApiError ? err.status : undefined,
        });
        const failed = connectFailedMessage(intl, config.label);
        toast.error(expected ? refusalText(err, intl, err.detail, failed) : failed);
        goPhase("idle");
      } finally {
        inFlight.delete(config.messageType);
      }
    },
    [config, entryPoint, goPhase, handledRef, intl, network, onConnected, onOpenChange, router, settledRef, track],
  );

  /**
   * The popup spent the code itself and the account is already connected — the
   * claim missed (a busy opener, or a marker a retry/second tab overwrote).
   * Without this the modal spins 90s, then stalls over a connect that worked.
   */
  const handlePopupFinished = useCallback(
    async (data: OAuthDoneBroadcast) => {
      if (data.nonce !== nonceRef.current) return;
      // Only an attempt in flight may settle — a nonce-less `done` (storage
      // blocked on both sides) would otherwise reach any mounted modal.
      if (phaseRef.current !== "connecting" && phaseRef.current !== "stalled") return;
      if (inFlight.has(config.messageType)) return; // our exchange owns it
      nonceRef.current = null;
      settledRef.current = true;
      clearOAuthPopupMarker(config.messageType);
      // A same-tab launch has no nonce, so a nonce-less `done` is not a popup.
      const finishedIn = launchRef.current === "popup" ? "popup" : "other_tab";
      track("oauth_connect_completed", { finished_in: finishedIn });
      goPhase("idle");
      onOpenChange(false);
      if (!onConnected) {
        router.replace("/settings/channels");
        return;
      }
      // Another document ran the exchange, so read the connection back.
      try {
        const { connectors } = await listConnectors();
        const connectionId = data.connection_id;
        // An id the list lacks is no other account of the network: the open lists read again, no more.
        const fresh = connectors.find((c) => (connectionId ? c.id === connectionId : c.platform === network));
        if (fresh) onConnected(fresh);
        else if (connectionId) notifyConnectorsChanged();
      } catch {
        /* the surface refetches on its own; nothing to tell the user */
      }
    },
    [config.messageType, goPhase, launchRef, network, nonceRef, onConnected, onOpenChange, phaseRef, router, settledRef, track],
  );

  // Claims only our own attempt, and only in flight: the channel is
  // origin-wide, and the always-mounted X reauth modal listens on it too.
  const canClaim = useCallback(
    (data: OAuthCallbackBroadcast) =>
      data.nonce === nonceRef.current &&
      (phaseRef.current === "connecting" || phaseRef.current === "stalled"),
    [nonceRef, phaseRef],
  );
  useOAuthCallbackChannels(config.messageType, handleCallbackData, canClaim, handlePopupFinished);
}
