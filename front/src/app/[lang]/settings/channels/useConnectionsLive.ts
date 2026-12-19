"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";

import {
  AI_APPS_ACTION,
  offersAiApps,
  runFailureToast,
  runFinishMessage,
  runFinishToastId,
} from "@/components/connectors/data/dataRunFinishMessage";
import { processingIssueText } from "@/components/connectors/processingIssue";
import { localizedStageLabel } from "@/components/connectors/processingStages";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { MAX_ACTIVE_POLL_MS } from "@/hooks/useAccountDataRun";
import {
  defaultAccountDataApi,
  subscribeAccountDataChanges,
  type AccountDataApi,
} from "@/services/accountData";
import type {
  AccountDataRunKind,
  AccountDataRunMode,
} from "@/types/accountData";
import type { ConnectorResponse } from "@/types/connector";

/**
 * The run this page is watching for one connection, plus the two things only
 * the digest that was on screen WHILE it ran can answer: what kind of run it is
 * (the terminal payload the list gets back is only a status) and whether the
 * connection had ever landed data before it.
 */
interface WatchedRun {
  runId: string;
  kind: AccountDataRunKind;
  mode?: AccountDataRunMode | null;
  hadEarlierSuccess: boolean;
}

export const TRAINING_TOAST_ID = "voice-training";

/** Connect/reconnect analysis — sub-minute stages, so the card must feel live. */
const PROCESSING_POLL_MS = 1000;
/** An import walks pages for minutes; 3 s is enough to move a percentage. */
const DATA_RUN_POLL_MS = 3000;
/** Nothing on the list is moving — no timer at all. */
const NO_POLL = 0;

interface Options {
  connections: ConnectorResponse[];
  /** Re-reads `GET /api/accounts` and writes it into the page's state. */
  reload: () => void | Promise<unknown>;
  /** Where a finished run is read from for its toast; tests inject a fake. */
  api?: AccountDataApi;
}

/**
 * Everything that makes the accounts list move on its own: the voice-training
 * toast, the processing → completed transition, both polls and the account-data
 * change bus.
 *
 * Split out of `page.tsx` (the page was 595 lines) on the seam
 * "what the page watches" vs "what the page does".
 */
export function useConnectionsLive({
  connections,
  reload,
  api = defaultAccountDataApi,
}: Options) {
  const [justCompletedIds, setJustCompletedIds] = useState<Set<string>>(new Set());
  const processingIdsRef = useRef<Set<string>>(new Set());
  const dataRunIdsRef = useRef<Map<string, WatchedRun>>(new Map());
  const reloadRef = useRef(reload);
  const apiRef = useRef(api);
  const router = useRouter();
  const routerRef = useRef(router);
  const intl = useIntl();
  const refreshUsage = useOptionalCalendarGate()?.refreshUsage;
  const intlRef = useRef(intl);
  // Synced in an effect, not during render: the polls read this from a timer,
  // so it only has to be current by the time one fires.
  useEffect(() => {
    reloadRef.current = reload;
    apiRef.current = api;
    routerRef.current = router;
    intlRef.current = intl;
  }, [reload, api, router, intl]);

  // The Toaster is app-global, but this page is the toast's only owner — no
  // other code updates or dismisses it. Left behind on navigation it would be
  // a frozen infinite spinner until reload; on return here it is re-created
  // from the live processing state anyway.
  useEffect(() => {
    return () => {
      toast.dismiss(TRAINING_TOAST_ID);
    };
  }, []);

  // Persistent toast for voice training progress — updates with stage
  useEffect(() => {
    const processing = connections.filter(
      (c) => c.processing_status === "processing",
    );
    if (processing.length === 0) return;

    const conn = processing[0];
    const stage = conn.processing_stage;
    const live = intlRef.current;
    // The card's stage labels; building_voice without the post count, and an
    // unknown stage says "writing style", as this toast always has.
    const message =
      stage === "fetching_posts" || stage === "analyzing_style" || stage === "fetching_replies"
        ? localizedStageLabel(live, stage, {
            postsFetched: stage === "analyzing_style" ? conn.posts_fetched_count : null,
            repliesFetched: conn.replies_fetched_count,
          })
        : stage === "building_voice"
          ? localizedStageLabel(live, stage)
          : live.formatMessage({
              id: "accounts.training.default",
              defaultMessage: "Analysing the channel's posts...",
            });
    toast.loading(message, { id: TRAINING_TOAST_ID, duration: Infinity });
  }, [connections]);

  // Detect completion: track processing → completed transitions
  useEffect(() => {
    const currentProcessing = new Set(
      connections
        .filter((c) => c.processing_status === "processing")
        .map((c) => c.id),
    );

    const newlyCompleted = [...processingIdsRef.current].filter(
      (id) =>
        !currentProcessing.has(id) &&
        connections.find((c) => c.id === id)?.processing_status === "completed",
    );

    if (newlyCompleted.length > 0) {
      toast.dismiss(TRAINING_TOAST_ID);
      const completedConn = connections.find((c) => c.id === newlyCompleted[0]);
      const issue = completedConn
        ? processingIssueText(intlRef.current, completedConn)
        : null;
      if (issue) {
        toast.warning(issue, { duration: 8000 });
      } else {
        const live = intlRef.current;
        const newPosts = completedConn?.new_posts_trained;
        const repliesFetched = completedConn?.replies_fetched_count;
        const base =
          newPosts != null && newPosts > 0
            ? live.formatMessage(
                {
                  id: "accounts.training.done_new_posts",
                  defaultMessage:
                    "Posts analysed! Found {count, plural, one {# new post} other {# new posts}} and updated the writing profile.",
                },
                { count: newPosts },
              )
            : newPosts === 0
              ? live.formatMessage({
                  id: "accounts.training.done_up_to_date",
                  defaultMessage: "Posts analysed! No new posts found — the writing profile is up to date.",
                })
              : live.formatMessage({
                  id: "accounts.training.done",
                  defaultMessage: "Posts analysed! Drafts will now fit this channel.",
                });
        const message =
          repliesFetched != null && repliesFetched > 0
            ? live.formatMessage(
                {
                  id: "accounts.training.done_with_replies",
                  defaultMessage: "{base} Also fetched & vectorized {count} of your replies.",
                },
                { base, count: repliesFetched },
              )
            : base;
        toast.success(message, { duration: 5000 });
      }
      setJustCompletedIds(new Set(newlyCompleted));
      // Clear glow after animation
      setTimeout(() => setJustCompletedIds(new Set()), 1500);
    }

    processingIdsRef.current = currentProcessing;
  }, [connections]);

  // An account-data run finishing is the OTHER completion on this page: no
  // `processing_status` moves for it (a healthy import never touches the
  // connection row), so it needs its own before/after on `active_run`.
  useEffect(() => {
    // connection id → the run in flight, which is the run to report.
    const running = new Map<string, WatchedRun>();
    for (const c of connections) {
      const active = c.data_summary?.active_run;
      if (!active) continue;
      const prev = dataRunIdsRef.current.get(c.id);
      const last = c.data_summary?.last_status;
      running.set(c.id, {
        runId: active.id,
        kind: active.kind,
        mode: active.mode,
        // Answered from the digest that is on screen WHILE the run walks, where
        // `last_status` is still the run BEFORE it. Sticky across polls for the
        // same run id, so the poll that lands it cannot flip the answer.
        hadEarlierSuccess:
          (prev?.runId === active.id && prev.hadEarlierSuccess) ||
          last === "completed" ||
          last === "partial",
      });
    }

    for (const [id, watched] of dataRunIdsRef.current) {
      if (running.has(id)) continue;
      const conn = connections.find((c) => c.id === id);
      const summary = conn?.data_summary;
      if (!summary) continue;
      // `active_run` clearing means the run ENDED, not that it succeeded: it
      // also clears on failed, cancelled and reset runs. `last_status` is the
      // newest terminal row on the wire, so it is what decides the toast — a
      // green "Account ready" after a failed import is the one line this page
      // must never print.
      const status = summary.last_status;
      if (
        status === "completed" || status === "partial" ||
        status === "failed" || status === "cancelled"
      ) {
        // This page can be the only watcher after the drawer closes.
        void refreshUsage?.();
      }
      if (status === "failed" || status === "cancelled") {
        // The digest carries the reason (`last_error_code` /
        // `last_error_message`), so the page says WHY without reading the run.
        const failure = runFailureToast(intlRef.current, {
          kind: watched.kind,
          mode: watched.mode,
          status,
          error_code: summary.last_error_code,
          error_message: summary.last_error_message,
        });
        if (failure) {
          const show = failure.tone === "error" ? toast.error : toast.info;
          show(failure.message, {
            id: runFinishToastId(watched.runId),
            duration: 8000,
          });
        }
        continue;
      }
      if (status !== "completed" && status !== "partial") continue;
      // What the run ADDED and cost, not the account's totals.
      // The card digest carries only the rollup, so the finished
      // run is read once — a rare event, where widening the digest would have
      // put per-run columns on a query this page polls every second.
      void announceFinishedRun(apiRef.current, intlRef.current, id, watched, () =>
        routerRef.current.push(AI_APPS_ACTION.href),
      );
    }

    dataRunIdsRef.current = running;
  }, [connections, refreshUsage]);

  // The cadence the list currently needs, computed in render. Connect analysis
  // wins when both are live — its stages are the faster-moving ones. Deriving a
  // NUMBER rather than reading `connections` inside the effect is what keeps one
  // timer alive across responses: keyed on `[connections]`, every poll response
  // tore the interval down and built a new one, so the real period was "however
  // long the response took", not the constant above.
  const hasProcessing = connections.some(
    (c) => c.processing_status === "processing",
  );
  const hasDataRun = connections.some((c) => c.data_summary?.active_run);
  const pollMs = hasProcessing
    ? PROCESSING_POLL_MS
    : hasDataRun
      ? DATA_RUN_POLL_MS
      : NO_POLL;

  // Visible-only elapsed time for the ceiling, so a tab left in the background
  // comes back to a live poll rather than to one declared stalled while nobody
  // was watching.
  const visibleMsRef = useRef(0);

  useEffect(() => {
    if (pollMs === NO_POLL) {
      // Nothing is running: the next run that starts gets a fresh ceiling.
      visibleMsRef.current = 0;
      return;
    }

    let timer: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;
    let visibleSince = isHidden() ? null : Date.now();
    const bankVisibleTime = () => {
      if (visibleSince !== null) {
        visibleMsRef.current += Date.now() - visibleSince;
        visibleSince = null;
      }
    };
    const schedule = () => {
      timer = setTimeout(tick, pollMs);
    };

    const tick = () => {
      if (stopped) return;
      if (isHidden()) {
        // Paused, not stopped: the timer stays alive so the list resumes the
        // instant the tab comes back, and the ceiling's clock stops meanwhile.
        bankVisibleTime();
        schedule();
        return;
      }
      if (visibleSince === null) visibleSince = Date.now();
      if (visibleMsRef.current + (Date.now() - visibleSince) > MAX_ACTIVE_POLL_MS) {
        // The same 30-minute ceiling `useAccountDataRun` uses, for the same
        // reason: a run that never reaches a terminal status must not leave a
        // tab asking for the whole accounts list every three seconds forever.
        // That hook owns the telemetry for the case; this one just stops.
        stopped = true;
        return;
      }
      void reloadRef.current();
      schedule();
    };

    const onVisibility = () => {
      if (stopped) return;
      if (isHidden()) {
        bankVisibleTime();
        return;
      }
      // Back in front: read now rather than waiting out the pending tick, so
      // the list is never a whole interval behind what the user is looking at.
      visibleSince = Date.now();
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      tick();
    };

    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", onVisibility);
    }
    schedule();

    return () => {
      stopped = true;
      bankVisibleTime();
      if (timer) clearTimeout(timer);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", onVisibility);
      }
    };
  }, [pollMs]);

  // A run started or cancelled from a drawer anywhere in the tree (a card, the
  // account page, the Data page) publishes on the change bus. Without this the
  // list would keep its stale digest until the next poll — and with no active
  // run there IS no next poll.
  useEffect(() => {
    return subscribeAccountDataChanges(() => {
      void reloadRef.current();
    });
  }, []);

  return { justCompletedIds };
}

/**
 * Read the run that just ended and toast what it added, under the run's own
 * toast id (`runFinishToastId`), so a run seen twice still shows one toast.
 */
async function announceFinishedRun(
  api: AccountDataApi,
  intl: IntlShape,
  connectionId: string,
  watched: WatchedRun,
  goToAiApps: () => void,
): Promise<void> {
  const id = runFinishToastId(watched.runId);
  try {
    const run = await api.getRun(connectionId, watched.runId);
    const message = runFinishMessage(intl, run);
    if (message)
      toast.success(message, {
        id,
        duration: 5000,
        // The next step, on the FIRST import only: an archive nothing reads is
        // worth nothing, and `/settings/ai-apps` is where reading it starts.
        ...(offersAiApps(run, watched.hadEarlierSuccess)
          ? { action: { label: intl.formatMessage(AI_APPS_ACTION.label), onClick: goToAiApps } }
          : {}),
      });
  } catch (error) {
    // The digest already said the run succeeded; only its numbers are missing.
    // console.error reaches product analytics through ErrorReporter.
    console.error("Could not read the finished account-data run", error);
    toast.success(
      intl.formatMessage({ id: "connectors.data_drawer.finish.fallback", defaultMessage: "Channel data updated" }),
      { id, duration: 5000 },
    );
  }
}

function isHidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}
