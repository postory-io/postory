"use client";
/**
 * The accounts' posting slots (Settings → Channels → Posting slots) on the
 * calendar: Day draws each free one as a faint row in its hour (a click opens
 * the composer at that time, on that slot's account), and "Reschedule…"
 * offers the account's next free one. Free is the server's answer
 * (`GET /api/accounts/{id}/slots`, `services/publish/queue.py`): a slot a
 * post could take now, the pace's minimum gap and daily cap counted against
 * every delivery of the account — whatever the calendar's filters show.
 */
import { useEffect, useState } from "react";
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext";
import { getAccountSlots, type PostingSlots } from "@/services/accountSlots";

export interface FreeSlot {
  at: Date;
  /** The accounts this slot is free on, in the order given. */
  connectionIds: string[];
}

/** One slot per instant, with every account it is free on; only those still ahead of `now`. */
export function mergeFreeSlots(
  freeByConnection: Readonly<Record<string, readonly string[] | undefined>>,
  now: Date,
): FreeSlot[] {
  const byInstant = new Map<number, string[]>();
  for (const [connectionId, free] of Object.entries(freeByConnection)) {
    for (const iso of free ?? []) {
      const ms = new Date(iso).getTime();
      if (!(ms > now.getTime())) continue;
      const ids = byInstant.get(ms) ?? [];
      if (!ids.includes(connectionId)) ids.push(connectionId);
      byInstant.set(ms, ids);
    }
  }
  return [...byInstant.entries()]
    .sort(([a], [b]) => a - b)
    .map(([ms, connectionIds]) => ({ at: new Date(ms), connectionIds }));
}

/**
 * These accounts' free slots in `[from, to)` (instants, at most three days),
 * read again whenever `version` changes — the calendar's deliveries moved —
 * so a slot just taken is never offered. An account still being read (or
 * failed) has none.
 */
export function useFreeSlots(
  connectionIds: readonly string[],
  from: string,
  to: string,
  version: string,
): Record<string, readonly string[] | undefined> {
  const key = [...connectionIds].sort().join(",");
  const [answers, setAnswers] = useState<Record<string, readonly string[] | undefined>>({});
  useEffect(() => {
    let live = true;
    const ids = key ? key.split(",") : [];
    void Promise.all(
      ids.map(async (id) => [id, (await getAccountSlots(id, { from, to }).catch(() => null))?.free] as const),
    ).then((pairs) => {
      if (live) setAnswers(Object.fromEntries(pairs));
    });
    return () => {
      live = false;
    };
  }, [key, from, to, version]);
  return answers;
}

/**
 * One read per account at a time for `useNextFreeSlots`: a list of cards on one
 * account shares the answer on its way, never a settled one (slots change in the
 * chat, an AI app, Settings and by the clock). A placement drops what is on its
 * way — read before it — and this listener, there since the module loaded, runs
 * before the cards' own, which then read again.
 */
const pendingReads = new Map<string, Promise<PostingSlots>>();
if (typeof window !== "undefined") {
  window.addEventListener(PUBLISH_BATCH_FINISHED_EVENT, () => pendingReads.clear());
}

function sharedAccountSlots(connectionId: string): Promise<PostingSlots> {
  const pending = pendingReads.get(connectionId);
  if (pending) return pending;
  const read: Promise<PostingSlots> = getAccountSlots(connectionId).finally(() => {
    if (pendingReads.get(connectionId) === read) pendingReads.delete(connectionId);
  });
  pendingReads.set(connectionId, read);
  return read;
}

/**
 * Each of `ids`' next free posting slot (its slots API's first `upcoming`, the one
 * Queue takes: `services/publish/queue.py`), read once per account and again for
 * every account when `version` changes — a post placed since took a slot. Missing
 * while read; null with none (slots off, or the read failed).
 */
export function useNextFreeSlots(ids: readonly string[], version: string | number = 0): Readonly<Record<string, string | null>> {
  const key = ids.join(",");
  const [read, setRead] = useState<{ version: string | number; slots: Record<string, string | null> }>({ version, slots: {} });
  const slots = read.version === version ? read.slots : {};
  useEffect(() => {
    let live = true;
    for (const id of key ? key.split(",") : []) {
      if (id in slots) continue;
      const keep = (at: string | null) => {
        if (live) setRead((prev) => ({ version, slots: { ...(prev.version === version ? prev.slots : {}), [id]: at } }));
      };
      sharedAccountSlots(id).then((answer) => keep(answer.upcoming[0] ?? null), () => keep(null));
    }
    return () => {
      live = false;
    };
    // `slots` is the cache this effect fills: read once per account and version.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, version]);
  return slots;
}

/** The earliest next free posting slot among `ids` (the composer's "Next free slot"). */
export function useNextFreeSlot(ids: readonly string[]): string | null {
  const slots = useNextFreeSlots(ids);
  const times = ids.map((id) => slots[id]).filter((at): at is string => !!at);
  if (times.length === 0) return null;
  return times.reduce((earliest, at) => (new Date(at) < new Date(earliest) ? at : earliest));
}

/** The account's next free slot after now, read fresh (Quick Reschedule opens on it). */
export async function nextFreeSlot(connectionId: string): Promise<Date | null> {
  const answer = await getAccountSlots(connectionId).catch(() => null);
  return answer?.upcoming.map((u) => new Date(u)).find((d) => d.getTime() > Date.now()) ?? null;
}

/**
 * Whether `at` is still one of the account's free slots, read fresh as Quick
 * Reschedule saves on it. A read that fails answers false: the form says the
 * slot was taken rather than save on a stale answer.
 */
export async function slotStillFree(connectionId: string, at: Date): Promise<boolean> {
  const answer = await getAccountSlots(connectionId).catch(() => null);
  return !!answer?.upcoming.some((u) => new Date(u).getTime() === at.getTime());
}
