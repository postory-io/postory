"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";

import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig";
import { refusalText } from "@/lib/apiErrorText";
import { captureWhenReady } from "@/lib/analyticsReady";
import { isConnectKey, type ConnectKey } from "@/lib/connectablePlatforms";
import { ApiError, getAuthToken, markFullPageNavigation } from "@/services/api";
import {
  consumeOAuthConnectWay,
  consumeOAuthEntryPoint,
  consumeOAuthReturnPath,
  notifyConnectorsChanged,
  setOAuthConnectWay,
  setOAuthEntryPoint,
} from "@/services/connectors";
import {
  META_ERROR,
  metaCallback,
  metaSelect,
  type MetaCandidate,
  type MetaEmptyReason,
} from "@/services/metaConnect";

export type MetaNetwork = "instagram" | "facebook";

/** Why a callback could not connect — each a panel with its own way on. */
export type MetaProblem =
  | { code: "cancelled" }
  | { code: "permissions_declined"; missing: string[] }
  | { code: "state_invalid" }
  | { code: "not_professional" }
  | { code: "not_available" }
  | { code: "slot_limit" }
  | { code: "failed"; detail?: string };

export type MetaCallbackState =
  | { kind: "loading" }
  | { kind: "select"; grantId: string; candidates: MetaCandidate[]; emptyReason: MetaEmptyReason | null }
  | { kind: "problem"; problem: MetaProblem };

/** Where an attempt lands when it set no return path: onboarding's step, else Channels. */
function homePathFor(entryPoint: string | undefined): string {
  return entryPoint === "welcome" ? "/welcome" : "/settings/channels";
}

/** A refusal the callback or select named, as the panel it shows. */
export function metaProblemOf(err: unknown, intl: IntlShape): MetaProblem {
  if (!(err instanceof ApiError)) return { code: "failed" };
  switch (err.code) {
    case META_ERROR.permissionsDeclined: {
      const missing = err.body?.missing ?? err.detailData?.missing;
      return {
        code: "permissions_declined",
        missing: Array.isArray(missing) ? missing.filter((m): m is string => typeof m === "string") : [],
      };
    }
    case META_ERROR.stateInvalid:
      return { code: "state_invalid" };
    case META_ERROR.notProfessional:
      return { code: "not_professional" };
    case META_ERROR.networkNotAvailable:
      return { code: "not_available" };
    case "social_account_limit":
      return { code: "slot_limit" };
  }
  // A 4xx with a plain message is the server telling the user why.
  const plain = err.status < 500 && !err.detailData ? refusalText(err, intl, err.detail, "") : undefined;
  return { code: "failed", detail: plain };
}

/**
 * The Meta callback page's controller: spend the code once, then connect, or
 * hand the candidates to the picker, or name the refusal. Every way on —
 * try again (a fresh authorize URL for the same tile, or another), leave —
 * goes back to where the attempt started.
 */
export function useMetaCallback(network: MetaNetwork) {
  const searchParams = useSearchParams();
  const router = useRouter();
  const intl = useIntl();
  const [state, setState] = useState<MetaCallbackState>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  // The tile the attempt started from: "try again" offers the same way in.
  const [way, setWay] = useState<ConnectKey>(network);
  const processedRef = useRef(false);
  // Read once at mount (single-use storage), kept for every later step.
  const attemptRef = useRef<{ entryPoint?: string; returnPath?: string; way: ConnectKey }>({ way: network });

  const label = PLATFORM_CONNECT_CONFIG[network].label;

  const fail = useCallback(
    (problem: MetaProblem, status?: number) => {
      captureWhenReady("oauth_connect_failed", {
        platform: network,
        connect_way: attemptRef.current.way,
        entry_point: attemptRef.current.entryPoint,
        reason: problem.code,
        status,
      });
      setState({ kind: "problem", problem });
    },
    [network],
  );

  const finish = useCallback(
    (connected: number) => {
      notifyConnectorsChanged();
      toast.success(
        intl.formatMessage(
          {
            id: "connectors.meta.connected",
            defaultMessage: "{count, plural, one {{platform} connected} other {# {platform} channels connected}}",
          },
          { count: Math.max(connected, 1), platform: label },
        ),
      );
      // Onboarding goes on where it was; elsewhere the new rows on Channels.
      router.replace(homePathFor(attemptRef.current.entryPoint));
    },
    [intl, label, router],
  );

  useEffect(() => {
    if (processedRef.current) return;
    processedRef.current = true;
    const storedWay = consumeOAuthConnectWay();
    attemptRef.current = {
      entryPoint: consumeOAuthEntryPoint(),
      returnPath: consumeOAuthReturnPath(),
      way: isConnectKey(storedWay) ? storedWay : network,
    };
    const attemptWay = attemptRef.current.way;
    queueMicrotask(() => setWay(attemptWay));
    const code = searchParams.get("code");
    const stateParam = searchParams.get("state");
    // The user cancelled on Meta's page (`error=access_denied`).
    if (searchParams.get("error")) {
      queueMicrotask(() => fail({ code: "cancelled" }));
      return;
    }
    if (!code || !stateParam) {
      queueMicrotask(() => fail({ code: "state_invalid" }));
      return;
    }
    // No Postory session in this browser: ask for the sign-in instead of
    // burning the single-use code on a 401.
    if (!getAuthToken()) {
      // The backend never sees this one: no request is made.
      captureWhenReady("oauth_connect_failed", {
        platform: network,
        connect_way: attemptWay,
        entry_point: attemptRef.current.entryPoint,
        reason: "no_session",
      });
      toast.error(
        intl.formatMessage(
          { id: "connectors.meta.no_session", defaultMessage: "Sign in to Postory, then connect {platform} again" },
          { platform: label },
        ),
      );
      router.replace("/login");
      return;
    }
    metaCallback(code, stateParam, attemptRef.current.entryPoint)
      .then((response) => {
        if (response.status === "connected") {
          finish(response.connections.length);
          return;
        }
        setState({
          kind: "select",
          grantId: response.grant_id ?? "",
          candidates: response.candidates,
          emptyReason: response.empty_reason ?? null,
        });
      })
      .catch((err: unknown) => {
        if (!(err instanceof ApiError && err.status < 500)) console.error(`${label} connection failed:`, err);
        fail(metaProblemOf(err, intl), err instanceof ApiError ? err.status : undefined);
      });
  }, [fail, finish, intl, label, network, router, searchParams]);

  /** Connect the picked candidates; a refusal keeps the picker (a slot dialog opens app-wide). */
  const select = useCallback(
    async (ids: string[]) => {
      if (state.kind !== "select" || busy) return;
      setBusy(true);
      try {
        const { connections } = await metaSelect(state.grantId, ids);
        finish(connections.length);
      } catch (err) {
        const problem = metaProblemOf(err, intl);
        // The plan's account cap: the limit dialog offers a slot; the grant still holds.
        if (problem.code === "slot_limit") return;
        if (!(err instanceof ApiError && err.status < 500)) console.error(`${label} selection failed:`, err);
        fail(problem, err instanceof ApiError ? err.status : undefined);
      } finally {
        setBusy(false);
      }
    },
    [busy, fail, finish, intl, label, state],
  );

  /** A fresh authorization for `key` (the attempt's own tile by default), from this tab. */
  const retry = useCallback(
    async (key: ConnectKey = attemptRef.current.way) => {
      setBusy(true);
      try {
        const { auth_url } = await PLATFORM_CONNECT_CONFIG[key].getAuthUrl();
        const { entryPoint, returnPath } = attemptRef.current;
        setOAuthEntryPoint(entryPoint, returnPath ?? homePathFor(entryPoint));
        setOAuthConnectWay(key);
        markFullPageNavigation();
        window.location.assign(auth_url);
      } catch (err) {
        const expected = err instanceof ApiError && err.status < 500;
        if (!expected) console.error("Failed to get auth URL:", err);
        const failed = intl.formatMessage({ id: "connectors.connect.start_failed", defaultMessage: "Failed to start connection flow" });
        toast.error(expected ? refusalText(err, intl, err.detail, failed) : failed);
        setBusy(false);
      }
    },
    [intl],
  );

  /** Back to where the attempt started. */
  const leave = useCallback(() => {
    router.replace(attemptRef.current.returnPath ?? homePathFor(attemptRef.current.entryPoint));
  }, [router]);

  return { state, busy, select, retry, leave, way };
}
