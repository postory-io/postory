"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { ApiError } from "@/services/api";
import {
  defaultAccountDataApi,
  emitAccountDataChange,
  type AccountDataApi,
} from "@/services/accountData";
import {
  isRunActive,
  type AccountDataRefreshTrigger,
  type AccountDataRun,
} from "@/types/accountData";

const POLL_MS = 1500;
/** A refresh walks ≤ 14 provider pages; stop following it well past that. */
const MAX_POLL_MS = 5 * 60 * 1000;

/** Run failures the user fixes by reconnecting (`platform_run.TOKEN_EXPIRED`, the refusals). */
export const RECONNECT_CODES: ReadonlySet<string> = new Set([
  "token_expired",
  "x_user_id_missing",
  "platform_user_id_missing",
]);

/** The networks a refresh reads with the account's own token (`platform_run.TOKEN_READ_PLATFORMS`). */
const TOKEN_READ_PLATFORMS = ["threads", "instagram", "facebook", "pinterest", "tiktok"];

/**
 * A token the network has refused on one of those: a refresh cannot read the
 * channel until it is reconnected (`platform_run.token_usable`). X reads through
 * a provider and Bluesky publicly, so their token state does not block a refresh.
 */
export function tokenBlocksRefresh(
  row: { platform: string; token_status?: string | null; requires_reauth?: boolean | null; capability_states?: Record<string, string> | null } | null,
): boolean {
  if (row?.platform === "tiktok" && row.capability_states?.analytics === "needs_reconnect") return true;
  if (!row || !TOKEN_READ_PLATFORMS.includes(row.platform)) return false;
  return row.requires_reauth === true || row.token_status === "revoked" || row.token_status === "refresh_failed";
}

/**
 * Why a refresh did not happen: no credits (429 `credit_limit`), a reconnect
 * first, the network gives nothing to read (LinkedIn), a style rebuild holds
 * the account (409 `refresh_active`), the provider's wall (503), or anything else.
 */
export type RefreshProblem = "no_credits" | "reconnect" | "not_supported" | "busy" | "provider" | "failed";

export interface RefreshOutcome {
  /** The finished run. */
  run: AccountDataRun;
}

export interface UseChannelRefreshOptions {
  connectionId: string | null;
  trigger: AccountDataRefreshTrigger;
  /** After the run's end: re-read what the page shows. */
  onFinished?: (outcome: RefreshOutcome) => void;
  api?: AccountDataApi;
}

export interface ChannelRefresh {
  /** A request or a run is in flight. */
  running: boolean;
  /** Credits the last refresh this page finished took (0 or 1). */
  lastCharged: number | null;
  problem: RefreshProblem | null;
  /** Ask for a refresh: the live run joined, or a new 1-credit run. */
  start: () => Promise<void>;
  /** Follow a run already in flight (the summary's `active_run`). */
  follow: (runId: string) => void;
}

function problemOf(err: unknown): RefreshProblem {
  if (!(err instanceof ApiError)) return "failed";
  if (err.status === 429) return "no_credits";
  if (err.code === "refresh_not_supported") return "not_supported";
  if (err.code && RECONNECT_CODES.has(err.code)) return "reconnect";
  if (err.status === 409) return "busy";
  if (err.status === 503) return "provider";
  return "failed";
}

/**
 * One channel's "Refresh now": `POST /data/refresh`, then the
 * run followed to its end. Shared by the Data page and Analytics; it starts
 * only on a press, and a press always reads the network again,
 * however fresh the data on screen is.
 */
export function useChannelRefresh({
  connectionId,
  trigger,
  onFinished,
  api = defaultAccountDataApi,
}: UseChannelRefreshOptions): ChannelRefresh {
  const gate = useOptionalCalendarGate();
  const [running, setRunning] = useState(false);
  const [lastCharged, setLastCharged] = useState<number | null>(null);
  const [problem, setProblem] = useState<RefreshProblem | null>(null);

  // Bumped per channel: a poll for another channel never writes here. Not on a
  // cleanup — React's dev double-mount would orphan a request already sent;
  // `mountedRef` stops a poll on a real unmount.
  const genRef = useRef(0);
  const connRef = useRef<string | null | undefined>(undefined);
  const mountedRef = useRef(false);
  const busyRef = useRef(false);
  const onFinishedRef = useRef(onFinished);
  const apiRef = useRef(api);
  const gateRef = useRef(gate);
  useEffect(() => {
    onFinishedRef.current = onFinished;
    apiRef.current = api;
    gateRef.current = gate;
  });

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (connRef.current === connectionId) return;
    connRef.current = connectionId;
    genRef.current += 1;
    busyRef.current = false;
    setRunning(false);
    setLastCharged(null);
    setProblem(null);
  }, [connectionId]);

  const finish = useCallback(
    (gen: number, id: string, run: AccountDataRun) => {
      if (gen !== genRef.current) return;
      busyRef.current = false;
      setRunning(false);
      if (run.status === "completed" || run.status === "partial") {
        setLastCharged(Number(run.credits_charged ?? 0));
      } else {
        setProblem(run.error_code && RECONNECT_CODES.has(run.error_code) ? "reconnect" : "failed");
      }
      emitAccountDataChange(id);
      void gateRef.current?.refreshUsage?.();
      onFinishedRef.current?.({ run });
    },
    [],
  );

  const poll = useCallback(
    (gen: number, id: string, runId: string) => {
      const startedAt = Date.now();
      const tick = async () => {
        if (gen !== genRef.current || !mountedRef.current) return;
        try {
          const run = await apiRef.current.getRun(id, runId);
          if (gen !== genRef.current) return;
          if (!isRunActive(run)) {
            finish(gen, id, run);
            return;
          }
        } catch (err) {
          // One blip is not the end of the run; the ceiling below is.
          console.error("Couldn't read the refresh run", err);
        }
        if (gen !== genRef.current) return;
        if (Date.now() - startedAt > MAX_POLL_MS) {
          busyRef.current = false;
          setRunning(false);
          setProblem("failed");
          return;
        }
        setTimeout(tick, POLL_MS);
      };
      setTimeout(tick, POLL_MS);
    },
    [finish],
  );

  const follow = useCallback(
    (runId: string) => {
      if (!connectionId || busyRef.current) return;
      busyRef.current = true;
      setRunning(true);
      poll(genRef.current, connectionId, runId);
    },
    [connectionId, poll],
  );

  const start = useCallback(async () => {
    if (!connectionId || busyRef.current) return;
    const gen = genRef.current;
    busyRef.current = true;
    setRunning(true);
    setProblem(null);
    try {
      const res = await apiRef.current.refresh(connectionId, { trigger, idempotency_key: crypto.randomUUID() });
      if (gen !== genRef.current) return;
      const run = res.run as AccountDataRun;
      // A new run holds 1 credit until it settles; the balance on screen follows it.
      if (!res.joined) gateRef.current?.trackSettlement?.(connectionId, run.id);
      if (isRunActive(run)) poll(gen, connectionId, run.id);
      else finish(gen, connectionId, run);
    } catch (err) {
      if (gen !== genRef.current) return;
      busyRef.current = false;
      setRunning(false);
      const kind = problemOf(err);
      setProblem(kind);
      if (kind === "failed") console.error("Couldn't start the channel refresh", err);
    }
  }, [connectionId, finish, poll, trigger]);

  return { running, lastCharged, problem, start, follow };
}
