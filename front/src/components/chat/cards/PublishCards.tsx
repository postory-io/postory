"use client";

import { ArrowUpRight, Check, Loader2, RotateCcw, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useIntl } from "react-intl";

import { usePublishTask } from "@/components/PublishTaskProvider";
import { reconnectChannel, type ReconnectTarget } from "@/components/connectors/reconnect";
import { useRetryFailedRows } from "@/components/post/useRetryFailedRows";
import { apiErrorText } from "@/lib/apiErrorText";
import { toast } from "sonner";
import { needsReconnect, publishFailureMessage } from "@/components/post/publishFailureMessage";
import { NextPartWhen } from "@/components/post/NextPartWhen";
import { POLL_INTERVAL } from "@/components/post/publishing/pollingPolicy";
import { longWait, nextWaitingPoll, transferStageMessage, waitMark } from "@/components/post/publishing/threadWait";
import { StatusDot } from "@/components/studio/chassis";
import { usePlanItemEditor } from "@/components/studio/workspace/usePlanItemEditor";
import { placementNetworks } from "@/components/studio/workspace/placementText";
import type { PublishOfferView, StudioAccountRef } from "@/components/studio/workspace/types";
import { partsOutLabel } from "@/lib/nextPart";
import { getPublishFailures, getPublishTasksStatus, type PublishTaskStatus } from "@/services/publish-tasks";
import { getScheduledPost } from "@/services/scheduled-posts";
import type { ScheduledPost } from "@/types/scheduled-post";
import type { ActionCard } from "@/types/session";

import { PublishConfirmCard } from "./PublishConfirmCard";

/** How long a status line keeps polling deliveries that have not settled; a thread between parts is waited out. */
const POLL_FOR_MS = 10 * 60 * 1000;

const LINE = "flex w-full max-w-[88%] flex-wrap items-center gap-x-3 gap-y-1 py-1";
const TEXT = "min-w-0 truncate text-[12.5px] text-dim";

/**
 * A reply's publish confirmation ("Publish now"): live only on
 * the newest reply until its `expiresAt` (the server spends it with the next
 * turn, and its tokens last 10 minutes); an older one reads no longer active, a
 * lapsed one expired.
 */
export function PublishOfferBlock({ card, accounts, live, publishing, disabled, onConfirm, onScheduleAt }: {
  card: ActionCard;
  accounts: StudioAccountRef[];
  /** The newest reply's, and the chat is the viewer's. */
  live: boolean;
  /** Its Publish now was pressed and the click's turn is running. */
  publishing?: boolean;
  disabled?: boolean;
  onConfirm?: (card: ActionCard) => void;
  /** A pace warning's gentler choice: queue the post at the card's `nextAllowedAt`. */
  onScheduleAt?: (card: ActionCard) => void;
}) {
  const expiresAt = card.expiresAt ? Date.parse(card.expiresAt) : NaN;
  const [lapsed, setLapsed] = useState(false);
  useEffect(() => {
    if (!live || Number.isNaN(expiresAt)) return;
    // The card turns to expired when its confirmation does, never on a stale clock read in render.
    const timer = setTimeout(() => setLapsed(true), Math.max(0, expiresAt - Date.now()));
    return () => clearTimeout(timer);
  }, [live, expiresAt]);

  const offer: PublishOfferView = {
    offerId: card.offerId ?? "",
    postId: card.postId ?? "",
    accountIds: card.connectionIds,
    previewText: card.preview ?? "",
    previews: card.previews,
    credits: card.credits ?? 0,
    paceWarnings: card.paceWarnings,
    scheduleAt: card.nextAllowedAt,
  };
  // Not the newest reply's: a later turn replaced or dropped it (never "expired" —
  // that is its 10 minutes running out).
  const state = !live ? "inactive" : lapsed ? "expired" : publishing ? "publishing" : "offered";
  return (
    <div className="py-1.5" data-testid="action-publish-offer">
      <PublishConfirmCard
        offer={offer}
        accounts={accounts}
        state={state}
        disabled={disabled}
        onConfirm={onConfirm ? () => onConfirm(card) : undefined}
        onScheduleAt={live && onScheduleAt ? () => onScheduleAt(card) : undefined}
      />
    </div>
  );
}

/**
 * The deliveries a Publish now click dispatched, under the reply that says so:
 * "Publishing · X, Bluesky" until each settles — a thread between parts how far it
 * got and when its next part goes — then one line per account:
 * Published with its link, or why it did not go out. A read-only view
 * passes `outcomes`, the owner's as the session read returned them: the line
 * shows those, never polls, and offers no Retry or Reconnect.
 */
export function PublishStatusLine({ card, accounts, boardGoing = false, onSettled, sessionId, canRetry = false, disabled, onReview, outcomes, quietUntilRead = false }: {
  card: ActionCard;
  accounts: StudioAccountRef[];
  /** The board still shows this line's post going out (its placement, read with the session). */
  boardGoing?: boolean;
  /** Its deliveries all settled while the board read them going — this line saw one going, or the
   *  board still says so: the board re-reads the post's state, once (its card said "Publishing" while
   *  this line said "Published"; a refusal final on the first poll). Not
   *  for one from history the board already reads settled. */
  onSettled?: () => void;
  sessionId?: string;
  canRetry?: boolean;
  disabled?: boolean;
  onReview?: () => void;
  /** Read-only: the owner's delivery outcomes (`SessionDetail.publishOutcomes`); set, the line never polls. */
  outcomes?: readonly PublishTaskStatus[];
  /** Nothing is said of a delivery the first read has not answered yet, where the board does not read it going. */
  quietUntilRead?: boolean;
}) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const { dispatchBatch } = usePublishTask();
  const retryRows = useRetryFailedRows();
  const originalIds = (card.taskIds ?? []).join(",");
  const [tracking, setTracking] = useState<{ source: string; ids: string[] } | null>(null);
  const idsKey = tracking?.source === originalIds ? tracking.ids.join(",") : originalIds;
  const [retrying, setRetrying] = useState<string | null>(null);
  const retryLock = useRef(false);
  const [scheduledRows, setScheduledRows] = useState<ScheduledPost[]>([]);
  const [pollVersion, setPollVersion] = useState(0);
  // A queued delivery published now has no publish task: its calendar row is read instead.
  const rowsKey = (card.scheduledPostIds ?? []).join(",");
  const [tasks, setTasks] = useState<PublishTaskStatus[]>([]);
  // Every delivery final; `sawGoing`: one was still going on an earlier poll.
  const [done, setDone] = useState<{ key: string; sawGoing: boolean } | null>(null);
  const firedRef = useRef<string | null>(null);
  const settledRef = useRef(onSettled);
  useEffect(() => { settledRef.current = onSettled; }, [onSettled]);
  const { openItem, modal: reviewModal } = usePlanItemEditor(sessionId ?? "", () => settledRef.current?.());
  const pollKey = `${idsKey}|${rowsKey}|${pollVersion}`;
  useEffect(() => {
    if (!done || done.key !== pollKey || firedRef.current === pollKey) return;
    if (!done.sawGoing && !boardGoing) return;
    firedRef.current = pollKey;
    settledRef.current?.();
  }, [done, boardGoing, pollKey]);

  const readOnly = outcomes !== undefined;
  // This card's own deliveries among the owner's outcomes, in the card's order.
  const given = useMemo(() => {
    const ids = [...(idsKey ? idsKey.split(",") : []), ...(rowsKey ? rowsKey.split(",") : [])];
    return ids.flatMap((id) => (outcomes ?? []).filter((t) => t.task_id === id));
  }, [outcomes, idsKey, rowsKey]);

  useEffect(() => {
    const ids = idsKey ? idsKey.split(",") : [];
    const rowIds = rowsKey ? rowsKey.split(",") : [];
    if (readOnly || (ids.length === 0 && rowIds.length === 0)) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let sawGoing = false;
    let until = Date.now() + POLL_FOR_MS;
    let mark: string | null = null;
    const poll = async () => {
      let pause = POLL_INTERVAL;
      try {
        const [response, rows] = await Promise.all([
          ids.length > 0 ? getPublishTasksStatus(ids) : Promise.resolve({ tasks: [] as PublishTaskStatus[] }),
          Promise.all(rowIds.map((id) => getScheduledPost(id))),
        ]);
        if (stopped) return;
        // The status read adds the user's other active publishes: only this card's own
        // deliveries are its lines, and only they decide when it stops polling.
        setScheduledRows(rows);
        const own = [...response.tasks.filter((t) => ids.includes(t.task_id)), ...rows.map(rowAsTask)];
        setTasks(own);
        if ([...ids, ...rowIds].every((id) => own.some((t) => t.task_id === id && t.status !== "processing"))) {
          setDone({ key: pollKey, sawGoing: sawGoing || pollVersion > 0 });
          return;
        }
        sawGoing = true;
        // A part went out since the last read: the board's card says so too.
        const stands = waitMark(own);
        if (mark !== null && mark !== stands) settledRef.current?.();
        mark = stands;
        const held = longWait(own);
        if (held) {
          pause = Math.max(POLL_INTERVAL, nextWaitingPoll(held) - Date.now());
          until = Date.now() + pause + POLL_FOR_MS;
        }
      } catch {
        // A failed poll is a blip: the next tick tries again (pollingPolicy).
      }
      if (!stopped && Date.now() < until) timer = setTimeout(poll, pause);
    };
    void poll();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [idsKey, rowsKey, pollKey, pollVersion, readOnly]);

  const retry = async (task: PublishTaskStatus) => {
    if (retryLock.current || !card.postId) return;
    retryLock.current = true;
    setRetrying(task.task_id);
    try {
      if (card.scheduledPostIds?.includes(task.task_id)) {
        // Read this exact row again: the hook enforces approved copy and optimistic concurrency.
        const row = await getScheduledPost(task.task_id);
        const accepted = await retryRows(card.postId, [row], {
          onChanged: () => { settledRef.current?.(); setPollVersion((v) => v + 1); },
          onReview: () => { void openItem({
            id: row.id, kind: "scheduled", postId: row.postId || card.postId!,
            accountId: row.socialConnectionId, at: row.scheduledAt,
            scheduledPostId: row.id, status: row.status,
          }); },
        });
        if (accepted) setTasks((old) => old.map((t) => t.task_id === task.task_id ? { ...t, status: "processing" } : t));
        return;
      }
      // Older receipts may predate durable ids in /status. Never start a fresh publish as a fallback.
      const target = task.publish_task_id ? task : (await getPublishFailures()).groups
        .find((group) => group.post_id === card.postId)?.tasks
        .find((t) => t.connection_id === task.connection_id && t.status === "failed");
      if (!target?.publish_task_id || !target.connection_id) { onReview?.(); return; }
      await dispatchBatch(card.postId, [target.connection_id], undefined, [target.publish_task_id], (batch) => {
        const replacement = batch.tasks.find((t) => t.connection_id === target.connection_id) ?? batch.tasks[0];
        if (!replacement) return;
        const nextIds = idsKey.split(",").map((id) => id === task.task_id ? replacement.task_id : id);
        setTracking({ source: originalIds, ids: nextIds });
        setTasks((old) => old.map((t) => t.task_id === task.task_id ? { ...t, task_id: replacement.task_id, status: "processing" } : t));
        setPollVersion((v) => v + 1);
        settledRef.current?.();
      });
    } catch (err) {
      toast.error(formatMessage({ id: "calendar.post_actions.retry_failed", defaultMessage: "Couldn't retry post" }), { description: apiErrorText(err, intl) });
    } finally {
      retryLock.current = false;
      setRetrying(null);
    }
  };

  const shown = readOnly ? given : tasks;
  // The viewer's accounts are not the owner's: a read-only line names each network from its outcome.
  const named = readOnly ? outcomeAccounts(given) : accounts;
  const settled = shown.filter((t) => t.status !== "processing");
  // A thread between parts, or an upload held by a network's limit: nothing is being sent now.
  const waiting = shown.filter((t) => longWait([t]));
  // Read-only: "Publishing" only for a delivery the owner's read says is still going.
  const unread = quietUntilRead && !boardGoing && tasks.length === 0;
  const pendingIds = unread ? [] : card.connectionIds.filter((id) => ![...settled, ...waiting].some((t) => t.connection_id === id)
    && (!readOnly || given.some((t) => t.status === "processing" && t.connection_id === id)));
  return (
    <div className="flex w-full flex-col gap-0.5" data-testid="action-publish-status">
      {settled.map((task) => {
        const network = placementNetworks(task.connection_id ? [task.connection_id] : [], named) || task.platform;
        if (task.status === "completed" && task.platform_deleted) {
          // Deleted from its platform since (its View opened a deleted post).
          return (
            <div key={task.task_id} className={LINE} data-testid="action-publish-deleted">
              <span className="flex min-w-0 items-center gap-2">
                <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><StatusDot tone="idle" /></span>
                <span className={TEXT}>
                  {formatMessage({ id: "calendar.post_card.deleted_from_platform", defaultMessage: "Deleted from {platform}" }, { platform: network })}
                </span>
              </span>
            </div>
          );
        }
        if (task.status === "completed") {
          return (
            <div key={task.task_id} className={LINE}>
              <span className="flex min-w-0 items-center gap-2">
                <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><Check className="size-3 text-run-text" data-testid="publish-success-icon" /></span>
                <span className={TEXT}>
                  {formatMessage({ id: "studio.card.published_on", defaultMessage: "Published · {network}" }, { network })}
                </span>
              </span>
              {task.permalink && (
                <a
                  href={task.permalink}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex shrink-0 items-center gap-1 text-[11px] text-spot-text hover:underline"
                >
                  {formatMessage({ id: "studio.card.view_post", defaultMessage: "View" })}
                  <ArrowUpRight className="size-3" aria-hidden />
                </a>
              )}
            </div>
          );
        }
        const why = publishFailureMessage(task, formatMessage);
        return (
          <div key={task.task_id} className={LINE}>
            <span className="flex min-w-0 items-center gap-2">
              <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><X className="size-3 text-block-text" data-testid="publish-failure-icon" /></span>
              <span className={TEXT}>
                {formatMessage({ id: "studio.card.publish_failed_on", defaultMessage: "Didn't publish · {network}" }, { network })}
              </span>
            </span>
            {!readOnly && needsReconnect(task) && <ReconnectButton account={{ platform: task.platform, connectionId: task.connection_id }} />}
            {canRetry && !readOnly && card.postId && (!card.scheduledPostIds?.includes(task.task_id) || scheduledRows.some((row) => row.id === task.task_id && row.status === "failed")) && <button
              type="button" disabled={disabled || retrying !== null} onClick={() => void retry(task)}
              className="flex shrink-0 items-center gap-1 text-[11px] text-spot-text hover:underline disabled:opacity-50"
            >
              {retrying === task.task_id ? <Loader2 className="size-3 animate-spin" aria-hidden /> : <RotateCcw className="size-3" aria-hidden />}
              {formatMessage({ id: "posts.card.retry", defaultMessage: "Retry" })}
            </button>}
            {why && <span className="w-full pl-5 text-xs text-dim">{why}</span>}
          </div>
        );
      })}
      {waiting.map((task) => {
        const stage = transferStageMessage(intl, task);
        const network = placementNetworks(task.connection_id ? [task.connection_id] : [], named) || task.platform;
        return (
          <div key={task.task_id} className={LINE} data-testid="action-publish-waiting">
            <span className="flex min-w-0 items-center gap-2">
              <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><StatusDot tone="run" pulse /></span>
              <span className={TEXT}>
                {stage || !task.next_part_at ? stage : (
                  <>
                    {partsOutLabel({ published: task.published_part_count ?? 1, parts: task.part_count ?? 2, at: task.next_part_at }, intl)}
                    {" · "}{network}{" · "}<NextPartWhen at={task.next_part_at} />
                  </>
                )}
              </span>
            </span>
          </div>
        );
      })}
      {pendingIds.length > 0 && (
        <div className={LINE}>
          <span className="flex min-w-0 items-center gap-2">
            {/* Going out: a turning mark, as the composer's channel avatars show it. */}
            <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><Loader2 className="size-3 animate-spin text-wait-text motion-reduce:animate-none" /></span>
            <span className={TEXT}>
              {formatMessage(
                { id: "studio.card.publishing_on", defaultMessage: "Publishing · {networks}" },
                { networks: placementNetworks(pendingIds, named) },
              )}
            </span>
          </span>
        </div>
      )}
      {reviewModal}
    </div>
  );
}

/** The accounts the outcomes went to, as the line names them (a read-only view has no owner accounts). */
function outcomeAccounts(tasks: readonly PublishTaskStatus[]): StudioAccountRef[] {
  const seen = new Map<string, StudioAccountRef>();
  for (const t of tasks) {
    if (!t.connection_id || seen.has(t.connection_id) || !t.platform || t.platform === "unknown") continue;
    seen.set(t.connection_id, {
      id: t.connection_id, platform: t.platform, platform_username: t.platform_username ?? null,
      platform_display_name: null, platform_avatar_url: null,
    });
  }
  return [...seen.values()];
}

/** A calendar row as the status line's task: published, failed, else still going. */
function rowAsTask(row: ScheduledPost): PublishTaskStatus {
  const status = row.status === "published" ? "completed"
    : row.status === "failed" || row.status === "cancelled" || row.status === "skipped" ? "failed" : "processing";
  return {
    task_id: row.id,
    status,
    platform: row.socialConnectionPlatform ?? "",
    permalink: row.platformPostUrl ?? undefined,
    failure_code: status === "failed" ? row.failureCode : null,
    media_reason: status === "failed" ? row.mediaReason : null,
    published_part_count: row.publishedPartCount,
    part_count: row.nextPart?.parts ?? row.postParts.length,
    next_part_at: status === "processing" ? row.nextPart?.at ?? null : null,
    delivery_stage: status === "processing" ? row.deliveryStage ?? null : null,
    connection_id: row.socialConnectionId,
    platform_username: row.socialConnectionUsername ?? undefined,
    platform_deleted: row.platformDeleted,
  };
}

/** A refused publish offer or click (or any placing refused for an account to reconnect), as one
 * line; the reply above says why in full. A reconnect refusal offers Reconnect. */
export function PublishRefusalLine({ card, accounts }: { card: ActionCard; accounts: StudioAccountRef[] }) {
  const { formatMessage } = useIntl();
  const reason = (() => {
    if (card.reconnect) return formatMessage({ id: "studio.composer.account_needs_reconnect", defaultMessage: "Needs reconnecting" });
    switch (card.code) {
      case "publish_offer_spent":
      case "publish_offer_expired":
      case "confirmation_mismatch":
      case "confirmation_expired":
        return formatMessage({ id: "studio.card.publish_expired", defaultMessage: "Publish button expired" });
      case "draft_changed":
        return formatMessage({ id: "studio.card.publish_changed", defaultMessage: "Post changed after the preview" });
      case "already_published":
        return formatMessage({ id: "studio.card.publish_already", defaultMessage: "Already published" });
      case "already_publishing":
        return formatMessage({ id: "studio.card.publish_in_flight", defaultMessage: "Already publishing" });
      case "partial_delivery":
        return formatMessage({ id: "studio.card.publish_partly_out", defaultMessage: "Partly published — retry it on its card" });
      default:
        return formatMessage({ id: "studio.card.publish_refused", defaultMessage: "Not published" });
    }
  })();
  const networks = placementNetworks(card.connectionIds, accounts);
  return (
    <div className={LINE} data-testid="action-failure-card">
      <span className="flex min-w-0 items-center gap-2">
        <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><X className="size-3 text-block-text" data-testid="publish-failure-icon" /></span>
        <span className={TEXT}>{[reason, networks || null].filter(Boolean).join(" · ")}</span>
      </span>
      {card.reconnect && <ReconnectButton account={refusedAccount(card.connectionIds, accounts)} />}
    </div>
  );
}

/** The one account a refusal names, to reconnect it here; several: none (Channels). */
function refusedAccount(connectionIds: readonly string[], accounts: readonly StudioAccountRef[]): ReconnectTarget | null {
  const account = connectionIds.length === 1 ? accounts.find((a) => a.id === connectionIds[0]) : undefined;
  return account ? { platform: account.platform, connectionId: account.id } : null;
}

/** A card's Reconnect: the account's connect flow over the chat (`reconnectChannel`). */
function ReconnectButton({ account }: { account: ReconnectTarget | null }) {
  const { formatMessage } = useIntl();
  return (
    <button
      type="button"
      onClick={() => reconnectChannel(account, "chat_card")}
      data-testid="action-reconnect-link"
      className="flex shrink-0 items-center gap-1 text-[11px] text-spot-text hover:underline"
    >
      {formatMessage({ id: "studio.composer.account_reconnect", defaultMessage: "Reconnect" })}
    </button>
  );
}
