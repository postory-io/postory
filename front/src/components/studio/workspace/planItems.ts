/**
 * What the Plan tab draws: its week's items as cards and free slots, per day.
 *
 * One card per post and time, not per account row (the Calendar's rule,
 * `lib/calendarGroups.ts`), and one free slot per time with every account it is
 * free on (`mergeFreeSlots`).
 */
import { worstStatus } from "@/lib/calendarGroups";
import { platformRank } from "@/lib/platformNames";
import { mergeFreeSlots } from "@/components/calendar/queueSlots";
import type { CalendarMedia, CalendarPostItem } from "@/types/calendar";
import type { PlanRowFacts } from "@/services/studioPlan";

import type { PlanItemView, StudioAccountRef } from "./types";

/** Why a card does not move. */
export type PlanMoveBlock = "unknown" | "posted" | "reminded" | "failed" | "mixed";

/**
 * Whether a card moves: whole, only while every delivery is queued, or it is a
 * dated draft. `known`: the plan told the post's accounts outside it — without
 * them a move could tear the post apart.
 */
export function planMoveBlock(post: Pick<PlanPostEntry, "kind" | "rows">, known: boolean): PlanMoveBlock | null {
  if (!known) return "unknown";
  if (post.kind === "draft") return null;
  const all = (...statuses: string[]) => post.rows.every((row) => statuses.includes(row.status ?? ""));
  if (all("pending")) return null;
  if (all("published", "publishing")) return "posted";
  if (all("reminded")) return "reminded";
  if (all("failed")) return "failed";
  return "mixed";
}

/** One post at one time: a row per account it goes to, in the networks' order. */
export interface PlanPostEntry {
  type: "post";
  key: string;
  at: string;
  kind: "scheduled" | "draft";
  rows: PlanItemView[];
  text?: string;
  media?: CalendarMedia[];
  fromThisChat: boolean;
  /** A delivery's status, the worst of its rows' (a failure never hides); null for a draft. */
  status: CalendarPostItem["status"] | null;
  /** What the status says, from the row it came from (`toGroupItem`'s rule). */
  facts: PlanRowFacts & { accountId: string };
  /** A reminder nobody posted at its time. */
  overdue: boolean;
}

/** One free time: the accounts it is free on. */
export interface PlanSlotEntry {
  type: "slot";
  key: string;
  at: string;
  accountIds: string[];
}

export type PlanEntry = PlanPostEntry | PlanSlotEntry;

/** The key rows of one card share: one post at one time. */
function postKey(item: PlanItemView): string {
  return `${item.kind}|${item.postId ?? item.id}|${new Date(item.at).getTime()}`;
}

/** A row's status as the Calendar draws it: a failure its account got later is history. */
function rowStatus(row: PlanItemView): CalendarPostItem["status"] {
  return row.superseded ? "superseded" : ((row.status ?? "pending") as CalendarPostItem["status"]);
}

/** The plan's accounts with a free slot at that instant, whatever the filter shows. */
export function freeAccountsAt(items: readonly PlanItemView[], at: string): Set<string> {
  const ms = new Date(at).getTime();
  return new Set(items.filter((item) => item.kind === "slot" && new Date(item.at).getTime() === ms).map((item) => item.accountId));
}

/** A date's local day, for a map's key. */
export function dayKey(date: Date): string {
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
}

/** The seven days from `weekStart` (local midnights, whatever the clock change). */
export function daysOf(weekStart: string): Date[] {
  const start = new Date(weekStart);
  return Array.from({ length: 7 }, (_, i) => new Date(start.getFullYear(), start.getMonth(), start.getDate() + i));
}

/**
 * The entries of each local day, in time order. `channels` are the accounts shown
 * (empty: all): a post stays while any of its accounts is, a slot keeps only those.
 */
export function planDays(
  items: readonly PlanItemView[],
  accounts: readonly StudioAccountRef[],
  channels: readonly string[],
  now: Date,
  /** The same posts' rows on accounts outside the plan: they join their card, never make one. */
  groupItems: readonly PlanItemView[] = [],
): Map<string, PlanEntry[]> {
  const shown = (id: string) => channels.length === 0 || channels.includes(id);
  const rank = (id: string) => platformRank(accounts.find((account) => account.id === id)?.platform);
  const entries: PlanEntry[] = [];

  const posts = new Map<string, PlanItemView[]>();
  const free: Record<string, string[]> = {};
  for (const item of items) {
    if (item.kind === "slot") {
      if (!shown(item.accountId)) continue;
      (free[item.accountId] ??= []).push(item.at);
    } else {
      const key = postKey(item);
      posts.set(key, [...(posts.get(key) ?? []), item]);
    }
  }
  for (const item of groupItems) {
    const key = postKey(item);
    const own = posts.get(key);
    if (own) posts.set(key, [...own, item]);
  }
  for (const [key, unsorted] of posts) {
    if (!unsorted.some((row) => shown(row.accountId))) continue;
    const rows = [...unsorted].sort((a, b) => rank(a.accountId) - rank(b.accountId));
    const kind = rows[0].kind === "draft" ? "draft" : "scheduled";
    const statuses = rows.map(rowStatus);
    const status = kind === "draft" ? null : worstStatus(statuses);
    const lead = rows[status ? statuses.indexOf(status) : 0] ?? rows[0];
    entries.push({
      type: "post", key, at: rows[0].at, kind, rows,
      text: rows.find((row) => row.text)?.text,
      media: rows.find((row) => row.media?.length)?.media,
      fromThisChat: rows.some((row) => row.fromThisChat),
      status,
      facts: { ...lead, platformDeleted: rows.every((row) => row.platformDeleted) },
      overdue: rows.some((row) => row.mode === "reminder" && row.status === "pending" && new Date(row.at) < now),
    });
  }
  for (const slot of mergeFreeSlots(free, now)) {
    const accountIds = [...slot.connectionIds].sort((a, b) => rank(a) - rank(b));
    entries.push({
      type: "slot", key: `slot|${slot.at.getTime()}`, at: slot.at.toISOString(), accountIds,
    });
  }

  const order = (entry: PlanEntry) => new Date(entry.at).getTime();
  entries.sort((a, b) => order(a) - order(b) || (a.type === b.type ? 0 : a.type === "post" ? -1 : 1));
  const byDay = new Map<string, PlanEntry[]>();
  for (const entry of entries) {
    const key = dayKey(new Date(entry.at));
    byDay.set(key, [...(byDay.get(key) ?? []), entry]);
  }
  return byDay;
}
