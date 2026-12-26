"use client";

import { ArrowUpRight } from "lucide-react";
import { useEffect, useState } from "react";
import { useIntl } from "react-intl";

import { POLL_INTERVAL } from "@/components/post/publishing/pollingPolicy";
import { StatusDot } from "@/components/studio/chassis";
import { ApiError } from "@/services/api";
import { getPublishTasksStatus, type PublishTaskStatus } from "@/services/publish-tasks";
import { getScheduledPost } from "@/services/scheduled-posts";
import type { ScheduledPost } from "@/types/scheduled-post";
import type { ActionCard, ReplyDelivery } from "@/types/session";

import { replyCodeReason } from "./ReplyOfferCard";

/** How long a status line keeps polling replies that have not settled. */
const POLL_FOR_MS = 10 * 60 * 1000;

const LINE = "flex w-full max-w-[88%] flex-wrap items-center gap-x-3 gap-y-1 py-1";

/** A queued reply's delivery as read now: its row, or `gone` (cancelled and deleted, a 404). */
export type QueuedRead = Pick<ScheduledPost, "status" | "platformPostUrl" | "failureCode"> | "gone";

/** What a reply card's Send did, now: how many went out, wait in the queue, failed or were cancelled. */
export function replyStatusCounts(card: ActionCard, tasks: PublishTaskStatus[], reads: Record<string, QueuedRead> = {}) {
  const deliveries = card.replyDeliveries ?? [];
  const taskIds = card.taskIds ?? [];
  const failedCodes: (string | null)[] = [];
  const urls: string[] = [];
  let sent = 0;
  let sending = 0;
  let failed = 0;
  let cancelled = 0;
  // The sent replies are the click's tasks: once polled, the poll says where each stands.
  if (tasks.length > 0) {
    for (const task of tasks) {
      if (task.status === "completed") { sent += 1; if (task.permalink) urls.push(task.permalink); }
      else if (task.status === "failed") { failed += 1; failedCodes.push(task.failure_code ?? null); }
      else sending += 1;
    }
    sending += Math.max(0, taskIds.length - tasks.length);
  } else {
    for (const d of deliveries) {
      if (d.status === "published") { sent += 1; if (d.url) urls.push(d.url); }
      else if (d.status === "publishing") sending += 1;
      else if (d.status === "failed") { failed += 1; failedCodes.push(d.code); }
    }
  }
  // A queued reply as its delivery stands now (read on load and while it waits).
  const queued: ReplyDelivery[] = [];
  for (const d of deliveries.filter((x) => x.status === "queued")) {
    const read = d.scheduledPostId ? reads[d.scheduledPostId] : undefined;
    if (read === "gone") cancelled += 1;
    else if (!read || read.status === "pending" || read.status === "reminded") queued.push(d);
    else if (read.status === "cancelled") cancelled += 1;
    else if (read.status === "published") { sent += 1; if (read.platformPostUrl) urls.push(read.platformPostUrl); }
    else if (read.status === "publishing") sending += 1;
    else { failed += 1; failedCodes.push(read.failureCode); }
  }
  return { sent, sending, queued, failed, cancelled, failedCodes, url: urls[0] ?? deliveries.find((d) => d.url)?.url ?? null };
}

/**
 * The replies a reply card's Send sent or queued, as one receipt
 * line: "Sent 1, 3 queued · Open". Sent ones are polled to their link; queued
 * ones can be cancelled like a scheduled post.
 */
export function ReplyStatusLine({ card, cancelled, disabled, onCancelQueued }: {
  card: ActionCard;
  /** Its queued replies were cancelled from here: no Cancel again. */
  cancelled?: boolean;
  disabled?: boolean;
  /** Cancels the queued replies (their deliveries' ids); none = read-only. */
  onCancelQueued?: (scheduledPostIds: string[]) => void;
}) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const idsKey = (card.taskIds ?? []).join(",");
  const queuedKey = (card.replyDeliveries ?? [])
    .flatMap((d) => (d.status === "queued" && d.scheduledPostId ? [d.scheduledPostId] : [])).join(",");
  const [tasks, setTasks] = useState<PublishTaskStatus[]>([]);
  const [reads, setReads] = useState<Record<string, QueuedRead>>({});

  useEffect(() => {
    const ids = idsKey ? idsKey.split(",") : [];
    const queuedIds = queuedKey ? queuedKey.split(",") : [];
    if (ids.length === 0 && queuedIds.length === 0) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const until = Date.now() + POLL_FOR_MS;
    const settled = new Set<string>();
    const poll = async () => {
      try {
        if (ids.length > 0) {
          const response = await getPublishTasksStatus(ids);
          if (stopped) return;
          // The read adds the user's other active publishes: only this card's own count.
          const own = response.tasks.filter((t) => ids.includes(t.task_id));
          setTasks(own);
          if (ids.every((id) => own.some((t) => t.task_id === id && t.status !== "processing"))) ids.splice(0);
        }
        // A queued reply's delivery, as it stands now: sent, cancelled (here or elsewhere) or still waiting.
        const waiting = queuedIds.filter((id) => !settled.has(id));
        const read = await Promise.all(waiting.map((id) => getScheduledPost(id).then(
          (row): [string, QueuedRead] => [id, { status: row.status, platformPostUrl: row.platformPostUrl, failureCode: row.failureCode }],
          (err: unknown): [string, QueuedRead] | null => (err instanceof ApiError && err.status === 404 ? [id, "gone"] : null),
        )));
        if (stopped) return;
        const known = read.filter((entry): entry is [string, QueuedRead] => entry !== null);
        for (const [id, row] of known) if (row === "gone" || !["pending", "reminded", "publishing"].includes(row.status)) settled.add(id);
        if (known.length) setReads((prev) => ({ ...prev, ...Object.fromEntries(known) }));
        if (ids.length === 0 && queuedIds.every((id) => settled.has(id))) return;
      } catch {
        // A failed poll is a blip: the next tick tries again.
      }
      if (!stopped && Date.now() < until) timer = setTimeout(poll, POLL_INTERVAL);
    };
    void poll();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [idsKey, queuedKey]);

  const counts = replyStatusCounts(card, tasks, reads);
  const queuedIds = counts.queued.flatMap((d) => (d.scheduledPostId ? [d.scheduledPostId] : []));
  const parts = [
    counts.sent > 0 && formatMessage({ id: "studio.reply_status.sent", defaultMessage: "Sent {count}" }, { count: counts.sent }),
    counts.sending > 0 && formatMessage({ id: "studio.reply_status.sending", defaultMessage: "sending {count}" }, { count: counts.sending }),
    counts.queued.length > 0 && formatMessage({ id: "studio.reply_status.queued", defaultMessage: "{count} queued" }, { count: counts.queued.length }),
    counts.failed > 0 && formatMessage({ id: "studio.reply_status.failed", defaultMessage: "{count} not sent" }, { count: counts.failed }),
    counts.cancelled > 0 && formatMessage({ id: "studio.reply_status.cancelled", defaultMessage: "{count} cancelled" }, { count: counts.cancelled }),
  ].filter((part): part is string => !!part);
  const text = parts.join(", ") || formatMessage({ id: "studio.reply_status.none", defaultMessage: "Nothing sent" });
  // Why the failed ones did not go, each reason once.
  const why = Array.from(new Set(counts.failedCodes.map((code) => replyCodeReason(code ?? "", intl, formatMessage({ id: "studio.reply_status.failed_other", defaultMessage: "The network didn't take it" }))))).join(" · ");
  const tone = counts.failed > 0 && counts.sent === 0 && counts.queued.length === 0 && counts.sending === 0
    ? "block"
    : counts.sending > 0 || counts.queued.length > 0 ? "wait" : "run";

  return (
    <div className={LINE} data-testid="reply-status-line">
      <span className="flex min-w-0 items-center gap-2">
        <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><StatusDot tone={tone} /></span>
        <span className="min-w-0 truncate text-[12.5px] text-dim">{text}</span>
      </span>
      {counts.url && (
        <a
          href={counts.url}
          target="_blank"
          rel="noopener noreferrer"
          className="tap-target flex shrink-0 items-center gap-1 text-[11px] text-spot-text hover:underline max-sm:min-h-10"
        >
          {formatMessage({ id: "studio.reply_status.open", defaultMessage: "Open" })}
          <ArrowUpRight className="size-3" aria-hidden />
        </a>
      )}
      {why && <span className="w-full pl-5 text-xs text-dim" data-testid="reply-status-why">{why}</span>}
      {queuedIds.length > 0 && !cancelled && onCancelQueued && (
        <button
          type="button"
          disabled={disabled}
          onClick={() => onCancelQueued(queuedIds)}
          className="tap-target shrink-0 text-[11px] text-spot-text hover:underline disabled:opacity-50 max-sm:min-h-10"
        >
          {formatMessage({ id: "studio.reply_status.cancel_queued", defaultMessage: "Cancel queued" })}
        </button>
      )}
    </div>
  );
}

/** A refused reply card click, as one line; a refreshed card or the reply above says the rest. */
export function ReplyRefusalLine({ card }: { card: ActionCard }) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const reason = card.code
    ? replyCodeReason(card.code, intl)
    : formatMessage({ id: "studio.reply_card.refused", defaultMessage: "Replies not sent" });
  return (
    <div className={LINE} data-testid="reply-refusal-line">
      <span className="flex min-w-0 items-center gap-2">
        <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><StatusDot tone="block" /></span>
        <span className="min-w-0 truncate text-[12.5px] text-dim">{reason}</span>
      </span>
    </div>
  );
}
