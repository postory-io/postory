/**
 * One calendar card per post and time, not per account row.
 *
 * The timeline feed has one item per `ScheduledPost` row, so a post sent to X,
 * Threads and Bluesky at 15:00 drew three near-identical cards in one cell.
 * Here rows of one post with the same `scheduledAt` merge into one GROUP item:
 * the first row's fields (accounts in `platformRank` order), the worst status
 * of its rows, and the rows themselves in `rows` for whatever acts per account
 * (the menu's Stats and Delete from the platform, the Day card's inline
 * actions, a drag that moves them together). A row at another time stays its
 * own card, one that went out far from its plan too; a draft is one card already.
 *
 * Pure: the feed keeps its rows (patches and refetches work on them) and every
 * view groups what it is about to draw.
 */
import { isSameDay } from "date-fns";
import { postsOnePart } from "@/lib/accountParts";
import { platformRank } from "@/lib/platformNames";
import type { CalendarPostItem } from "@/types/calendar";
import { soonestPart } from "@/lib/nextPart";

type Status = CalendarPostItem["status"];

/**
 * The group's status, worst first: a failure must never hide behind a sibling
 * that posted, and a group still going out reads as such. Cancelled and
 * skipped only when every row is (a group that posted on one account and was
 * cancelled on another posted).
 */
const ACTIVE_RANK: Status[] = ["failed", "publishing", "pending", "reminded", "published"];

export function worstStatus(statuses: Status[]): Status {
  for (const s of ACTIVE_RANK) if (statuses.includes(s)) return s;
  // A failure the account got later went out in the end.
  if (statuses.includes("superseded")) return "superseded";
  return statuses.every((s) => s === "cancelled") ? "cancelled" : "skipped";
}

/** Accounts sent for one planned time go out minutes apart (a video's upload, a retry): still one card. */
const NEAR_PLAN_MS = 60 * 60_000;

/**
 * The key rows of one card share. Drafts and direct deliveries never merge. A
 * row that went out on another day than planned, or over an hour from it, sits
 * where it really went out, with the accounts that went out in that same hour.
 */
function groupKey(it: CalendarPostItem): string | null {
  if (it.postStatus || it.delivery) return null;
  const plan = new Date(it.scheduledAt);
  const key = `${it.postId}|${plan.getTime()}`;
  if (!it.publishedAt) return key;
  const out = new Date(it.publishedAt);
  const near = Math.abs(out.getTime() - plan.getTime()) <= NEAR_PLAN_MS && isSameDay(out, plan);
  return near ? key : `${key}|${it.date}T${(it.startTime ?? "").slice(0, 2)}`;
}

function byAccount(a: CalendarPostItem, b: CalendarPostItem): number {
  return (
    platformRank(a.socialConnectionPlatform) - platformRank(b.socialConnectionPlatform) ||
    (a.socialConnectionUsername ?? "").localeCompare(b.socialConnectionUsername ?? "")
  );
}

/** A group of rows as one item; a lone row is returned as it is. */
export function toGroupItem(rows: CalendarPostItem[]): CalendarPostItem {
  if (rows.length === 1) return rows[0];
  const sorted = [...rows].sort(byAccount);
  const status = worstStatus(sorted.map((r) => r.status));
  // What the status says comes from the row it came from: its mode (a
  // reminder group reads "Reminder") and why it failed. "Deleted" only when
  // every account's copy is gone, never one account's beside a failure.
  const lead = sorted.find((r) => r.status === status) ?? sorted[0];
  // An upload's stage names its network: the lead's, said only on that network.
  const stage = lead.socialConnectionPlatform === sorted[0].socialConnectionPlatform ? lead.deliveryStage : undefined;
  return {
    ...sorted[0],
    deliveryStage: stage,
    // The soonest next part of the accounts whose thread waits between parts, or whose live post waits for its comment.
    nextPart: status === "publishing" || status === "published" ? soonestPart(sorted.map((r) => r.nextPart)) : undefined,
    status,
    mode: lead.mode,
    failureCode: lead.failureCode,
    mediaReason: lead.mediaReason,
    platformDeleted: sorted.every((r) => r.platformDeleted),
    rows: sorted,
  };
}

/**
 * Merge the rows of one post at one time. Order is kept: a group sits where
 * its first row was.
 */
export function groupCalendarItems(items: CalendarPostItem[]): CalendarPostItem[] {
  const buckets = new Map<string, CalendarPostItem[]>();
  const order: (string | CalendarPostItem)[] = [];
  for (const it of items) {
    const key = groupKey(it);
    if (key === null) {
      order.push(it);
      continue;
    }
    const bucket = buckets.get(key);
    if (bucket) bucket.push(it);
    else {
      buckets.set(key, [it]);
      order.push(key);
    }
  }
  return order.map((entry) => (typeof entry === "string" ? toGroupItem(buckets.get(entry)!) : entry));
}

/** The rows behind a card: a group's rows, else the item itself. */
export function rowsOf(item: CalendarPostItem): CalendarPostItem[] {
  return item.rows ?? [item];
}

/**
 * Whether some account of a group sends its own copy (a per-account variant):
 * the rows' previews or thread shapes differ. A network that posts one part sends
 * part 1 of a shared thread: its single part is no copy of its own.
 */
export function hasAccountVariants(item: CalendarPostItem): boolean {
  const rows = rowsOf(item);
  const shaped = rows.filter((r) => !postsOnePart(r.socialConnectionPlatform));
  return rows.some((r) => r.contentPreview !== rows[0].contentPreview)
    || shaped.some((r) => (r.partCount ?? 1) !== (shaped[0].partCount ?? 1));
}

/** Sort by time of day, then by account, the order every cell lists its cards in. */
export function byTimeOfDay(a: CalendarPostItem, b: CalendarPostItem): number {
  return (a.startTime ?? "").localeCompare(b.startTime ?? "") || byAccount(a, b);
}
