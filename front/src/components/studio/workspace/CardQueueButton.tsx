"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";

import { fetchQueueTime, type QueueTime } from "@/services/studioPlan";

import { formatSlotTime, placementWhen } from "./placementText";
import { QueueSplitButton, type QueueSplitButtonProps } from "./QueueSplitButton";
import type { StudioAccountRef } from "./types";

/**
 * The time a board card's Queue would take on `accountIds` now — the server's one
 * rule (`schedule_queue.queue_time`: its placed slot, else the spread day, else each
 * account's next slot) — read again whenever the accounts or `version`
 * change, and when the window comes back into view (a post placed elsewhere meanwhile).
 * Not read while `active` is off (a turn still writing the card: the server has no such
 * post yet). Undefined while read; null when the read failed. `recheck` reads it fresh:
 * the answer, or null for anything that is not one — an error, a non-2xx, no answer in
 * `CHECK_TIMEOUT_MS`, no account to read for.
 */
export function useCardQueueTime(
  sessionId: string,
  postId: string,
  accountIds: readonly string[],
  version: string,
  active = true,
): { time: QueueTime | null | undefined; recheck: () => Promise<QueueTime | null> } {
  const ids = accountIds.join(",");
  const key = `${sessionId}|${postId}|${ids}|${version}`;
  const [read, setRead] = useState<{ key: string; time: QueueTime | null } | null>(null);
  const [returns, setReturns] = useState(0);
  useEffect(() => {
    const back = () => { if (document.visibilityState === "visible") setReturns((count) => count + 1); };
    window.addEventListener("focus", back);
    document.addEventListener("visibilitychange", back);
    return () => {
      window.removeEventListener("focus", back);
      document.removeEventListener("visibilitychange", back);
    };
  }, []);
  useEffect(() => {
    if (!active || !sessionId || !ids) return;
    // A stale read is dropped, never aborted: Next's patched fetch leaks an
    // unhandled AbortError on every aborted signal, which the dev overlay shows
    // on each card edit (apiRetry.ts explains the leak).
    let live = true;
    fetchQueueTime(sessionId, postId, ids.split(",")).then(
      (time) => { if (live) setRead({ key, time }); },
      () => { if (live) setRead({ key, time: null }); },
    );
    return () => { live = false; };
    // `key` holds every input of the read; `returns` asks for it again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, active, returns]);
  const recheck = useCallback(async (): Promise<QueueTime | null> => {
    if (!sessionId || !ids) return null;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    // Our own clock, never only the fetch's signal: an aborted apiRequest never settles.
    const late = new Promise<null>((resolve) => { timer = setTimeout(() => { controller.abort(); resolve(null); }, CHECK_TIMEOUT_MS); });
    try {
      const time = await Promise.race([fetchQueueTime(sessionId, postId, ids.split(","), controller.signal), late]);
      if (time) setRead({ key, time });
      return time;
    } catch {
      return null;
    } finally {
      clearTimeout(timer);
    }
  }, [sessionId, postId, ids, key]);
  return { time: read?.key === key ? read.time : undefined, recheck };
}

/** How long the click waits for its fresh read before it sends nothing. */
export const CHECK_TIMEOUT_MS = 10_000;

/** Whether two reads name the same times on the same accounts. */
function sameTimes(a: QueueTime, b: QueueTime): boolean {
  const flat = (t: QueueTime) => t.times.map((x) => `${x.connectionId}@${new Date(x.at).getTime()}`).sort().join(",");
  return flat(a) === flat(b);
}

/** "Sat 9:00 AM", or each account's own ("X Sat 9:00 AM · Threads Sun 1:00 PM") when they differ. */
function timesWhen(time: QueueTime, accounts: StudioAccountRef[], intl: IntlShape): string {
  if (time.at) return formatSlotTime(time.at, intl);
  return placementWhen(null, time.times.map((t) => t.connectionId), time.times, accounts, intl).join(" · ");
}

export interface CardQueueButtonProps extends Omit<QueueSplitButtonProps, "queueTime" | "queueHint"> {
  sessionId: string;
  postId: string;
  /** The accounts the card's Queue places on (`placingAccountIds`). */
  accountIds: string[];
  accounts: StudioAccountRef[];
  /** Changes whenever a placement may have moved the time: anything placed, a draft moved. */
  version: string;
  /** Off while a turn runs: a card it is still writing is not on the server yet. */
  active?: boolean;
}

/**
 * A board card's placing button. Its Queue shows the time the click takes — one for
 * every account, else each account's own on hover — and reads it fresh on the click.
 * It sends only when that read answers with the time shown (fail closed): a time moved
 * since (a post placed elsewhere), or none shown yet, is shown and told; a read that
 * fails (an error, a non-2xx, a timeout) is told — either way nothing is sent and the
 * next click tries again. An answer of no slot at all sends nothing either: it is told,
 * pointing to a picked time, and the button drops its time.
 */
export function CardQueueButton({ sessionId, postId, accountIds, accounts, version, active = true, onQueue, ...props }: CardQueueButtonProps) {
  const intl = useIntl();
  const reading = props.queued || props.slotsOff ? [] : accountIds;
  const { time, recheck } = useCardQueueTime(sessionId, postId, reading, version, active);
  const checking = useRef(false);
  const queueTime = time?.at ? formatSlotTime(time.at, intl) : null;
  const queueHint = time && time.times.length > 0
    ? intl.formatMessage(
        { id: "studio.work.queue_hint", defaultMessage: "Next free slot: {when}" },
        {
          when: placementWhen(time.at, time.times.map((t) => t.connectionId), time.at ? undefined : time.times, accounts, intl)
            .join(" · "),
        },
      )
    : null;
  const queue = async () => {
    if (checking.current || !onQueue) return;
    checking.current = true;
    try {
      const shown = time;
      const fresh = await recheck();
      if (!fresh) {
        toast.error(intl.formatMessage({
          id: "studio.work.queue_time_unchecked",
          defaultMessage: "Couldn't check the next free slot. Try again.",
        }));
        return;
      }
      if (fresh.times.length === 0) {
        toast(intl.formatMessage({
          id: "studio.work.queue_no_slot",
          defaultMessage: "No free slot on these accounts. Pick a time instead.",
        }));
        return;
      }
      if (!(shown && sameTimes(shown, fresh))) {
        toast(intl.formatMessage(
          { id: "studio.work.queue_time_moved", defaultMessage: "The next free slot is now {time}." },
          { time: timesWhen(fresh, accounts, intl) },
        ));
        return;
      }
      onQueue();
    } finally {
      checking.current = false;
    }
  };
  return <QueueSplitButton {...props} onQueue={onQueue ? () => void queue() : undefined} queueTime={queueTime} queueHint={queueHint} />;
}
