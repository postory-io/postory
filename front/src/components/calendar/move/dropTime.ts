/**
 * Where a moved calendar card lands, and what the move changes — pure, so the
 * rules the drag, the keyboard and "Reschedule…" share are tested once.
 *
 * Every time here is local wall time: a slot's `date` is "yyyy-MM-dd" and its
 * `hour` 0-23 in the browser's zone, and the result is a Date the caller sends
 * as UTC (`toISOString()`).
 */
import { addDays, format } from "date-fns";
import { isDayPast, isHourSlotPast, nextValidSlot } from "@/components/post/scheduleTime";
import { rowsOf } from "@/lib/calendarGroups";
import type { CalendarPostItem } from "@/types/calendar";
import { lineKey } from "@/lib/direction";

/** A drop's minute snaps to this step, and the arrow keys move by it. */
export const SNAP_MINUTES = 15;

/** Settled unpublished rows: a move re-arms them to pending, only on a card made of nothing else. */
const REARMABLE = new Set(["failed", "cancelled", "skipped"]);

/** A Week/Day hour cell (`hour` set) or a Month day (`hour` null). */
export interface DropSlot {
  date: string;
  hour: number | null;
}

export interface DropTime {
  at: Date;
  /** The whole slot is behind us: the drop is refused. */
  past: boolean;
  /** The clocks skip this wall time (a spring-forward hour): the drop is refused. */
  gap?: boolean;
}

function localTime(date: string, hour: number, minute: number): Date {
  const [y, m, d] = date.split("-").map(Number);
  return new Date(y, m - 1, d, hour, minute, 0, 0);
}

/**
 * The instant of a local wall time, or null when the clocks skip it (Warsaw's
 * 02:30 on the last Sunday of March): `new Date` would quietly make it 03:30.
 */
export function wallTime(date: string, hour: number, minute: number): Date | null {
  const at = localTime(date, hour, minute);
  const same =
    format(at, "yyyy-MM-dd") === date && at.getHours() === hour && at.getMinutes() === minute;
  return same ? at : null;
}

const HOUR_MS = 3_600_000;

/**
 * The instant a pointer target names, by real time like the keyboard: a
 * spring-gap wall time is null, and an autumn wall time that happens twice is
 * the occurrence on `ref`'s side of the change (its UTC offset) — so a card
 * put back on its own displayed quarter keeps its own instant, never the
 * other one an hour off (`new Date` always takes the first).
 */
export function wallInstant(date: string, hour: number, minute: number, ref?: Date | null): Date | null {
  const first = wallTime(date, hour, minute);
  if (!first) return null;
  const shows = (d: Date) => format(d, "yyyy-MM-dd") === date && d.getHours() === hour && d.getMinutes() === minute;
  const occurrences = [-HOUR_MS, 0, HOUR_MS]
    .map((delta) => new Date(first.getTime() + delta))
    .filter(shows);
  if (occurrences.length < 2 || !ref) return occurrences[0] ?? first;
  return occurrences.find((d) => d.getTimezoneOffset() === ref.getTimezoneOffset()) ?? occurrences[0];
}

/** The minute a pointer `offsetY` px into an hour cell `height` px tall picks: 0, 15, 30 or 45. */
export function snapMinute(offsetY: number, height: number): number {
  if (!(height > 0) || !Number.isFinite(offsetY)) return 0;
  const ratio = Math.min(Math.max(offsetY / height, 0), 0.9999);
  return Math.floor((ratio * 60) / SNAP_MINUTES) * SNAP_MINUTES;
}

/**
 * The time a card dropped on `slot` gets, as the ghost shows it. An hour cell
 * takes its hour and the snapped `minute` — a quarter already gone is past,
 * never quietly bumped to a time the user did not pick; a Month day keeps the
 * card's own time of day (`keepTime` "HH:MM[:SS]", noon without one), today's
 * gone time moving up to the next valid slot (the ghost names it). `ref` (the
 * card's own instant) picks the occurrence of an autumn repeated wall time
 * (`wallInstant`). A slot wholly in the past refuses.
 */
export function dropTime(
  slot: DropSlot,
  {
    minute = 0,
    keepTime = null,
    now,
    ref = null,
  }: { minute?: number; keepTime?: string | null; now: Date; ref?: Date | null },
): DropTime {
  if (slot.hour !== null) {
    const at = wallInstant(slot.date, slot.hour, minute, ref);
    if (isHourSlotPast(localTime(slot.date, slot.hour, 0), now)) {
      return { at: at ?? localTime(slot.date, slot.hour, minute), past: true };
    }
    if (!at) return { at: localTime(slot.date, slot.hour, minute), past: false, gap: true };
    return { at, past: at <= now };
  }
  const [hh, mm] = (keepTime ?? "12:00").split(":").map(Number);
  const h = Number.isFinite(hh) ? hh : 12;
  const min = Number.isFinite(mm) ? mm : 0;
  const at = wallInstant(slot.date, h, min, ref);
  if (isDayPast(localTime(slot.date, 0, 0), now)) return { at: at ?? localTime(slot.date, h, min), past: true };
  if (!at) return { at: localTime(slot.date, h, min), past: false, gap: true };
  return { at: at <= now ? nextValidSlot(now) : at, past: false };
}

/** The ms past the 15-minute grid (in real time, so a repeated autumn hour keeps its instant). */
function offGrid(at: Date): number {
  return ((at.getMinutes() % SNAP_MINUTES) * 60 + at.getSeconds()) * 1000 + at.getMilliseconds();
}

/**
 * A keyboard move's next time. ↑/↓ step 15 minutes, landing on the grid (9:07
 * goes to 9:00 or 9:15); ←/→ a day at the same wall time. Null for any other
 * key; `{ gap: true }` when that day's clocks skip the time.
 */
export function stepTime(at: Date, key: string): { at: Date; gap?: boolean } | null {
  const off = offGrid(at);
  switch (key) {
    case "ArrowUp":
      return { at: new Date(at.getTime() - (off || SNAP_MINUTES * 60_000)) };
    case "ArrowDown":
      return { at: new Date(at.getTime() - off + SNAP_MINUTES * 60_000) };
    case "ArrowLeft":
    case "ArrowRight": {
      const next = addDays(at, lineKey(key) === "ArrowLeft" ? -1 : 1);
      const gap = next.getHours() !== at.getHours() || next.getMinutes() !== at.getMinutes();
      return gap ? { at: next, gap: true } : { at: next };
    }
    default:
      return null;
  }
}

/** The slot `at` falls in: its hour cell, or its Month day when `byDay`. */
export function slotOf(at: Date, byDay: boolean): DropSlot {
  return { date: format(at, "yyyy-MM-dd"), hour: byDay ? null : at.getHours() };
}

export const isDraftItem = (item: CalendarPostItem) => item.postStatus === "draft";
/** A post in the Archive: no delivery to retime, and no draft to re-date (restore it first). */
export const isArchivedItem = (item: CalendarPostItem) => item.postStatus === "archived";

/**
 * Re-arming a row the user approved in an AI app hands it back to the live
 * draft (`delivery_rearm.adopt_owner_delivery`): a drag that promises a time
 * change would change the copy. Such a row goes through Retry or the composer.
 */
export function isApprovedRearm(row: CalendarPostItem): boolean {
  return !!row.approvedDelivery && (row.status === "reminded" || REARMABLE.has(row.status));
}

/**
 * The rows a move retimes, planned on the whole card before anything is left
 * out. Its pending rows (auto or reminder) move, and only they: a settled
 * sibling never stands in for them. A card with no pending row moves only when
 * every row is failed, cancelled or skipped and none is frozen on copy
 * approved in an AI app — the explicit re-arm. Anything else (a row published,
 * publishing, reminded or approved) blocks the gesture (`moveBlock`).
 */
export function movableRows(item: CalendarPostItem): CalendarPostItem[] {
  if (item.postStatus) return [];
  const rows = rowsOf(item);
  const pending = rows.filter((r) => r.delivery !== "direct" && r.status === "pending");
  if (pending.length > 0) return pending;
  const rearm = rows.every((r) => r.delivery !== "direct" && REARMABLE.has(r.status) && !isApprovedRearm(r));
  return rearm ? rows : [];
}

/** Why a card cannot move, for its toast; null when it can. */
export type MoveBlock = "published" | "approved" | "reminded" | "archived";

export function moveBlock(item: CalendarPostItem): MoveBlock | null {
  if (canMoveItem(item)) return null;
  if (isArchivedItem(item)) return "archived";
  const rows = rowsOf(item);
  // Published, going out or deleted from its platform: nothing to retime.
  if (rows.some((r) => r.delivery === "direct" || !(REARMABLE.has(r.status) || r.status === "reminded"))) {
    return "published";
  }
  return rows.some(isApprovedRearm) ? "approved" : "reminded";
}

/** A draft or a card with a row to retime moves; publishing, published and archived never do. */
export function canMoveItem(item: CalendarPostItem): boolean {
  return isDraftItem(item) || movableRows(item).length > 0;
}

/** What one move writes, and what undoing it writes back. */
export type MovePlan =
  | { kind: "draft"; postId: string; ids: string[]; to: string; from: string; undoable: true }
  | {
      kind: "rows";
      postId: string;
      ids: string[];
      to: string;
      /** Each row as the calendar read it: the write is refused unless it still holds. */
      from: { id: string; at: string; status: CalendarPostItem["status"] }[];
      /** Every row was pending: a time-only Undo puts it back as it was. A
       *  re-armed row's Undo would leave it armed at a time the user had
       *  cancelled, so none is offered. */
      undoable: boolean;
    };

export function planMove(item: CalendarPostItem, at: Date): MovePlan | null {
  const to = at.toISOString();
  if (isDraftItem(item)) {
    return { kind: "draft", postId: item.postId, ids: [item.id], to, from: item.scheduledAt, undoable: true };
  }
  const rows = movableRows(item);
  if (rows.length === 0) return null;
  return {
    kind: "rows",
    postId: item.postId,
    ids: rows.map((r) => r.id),
    to,
    from: rows.map((r) => ({ id: r.id, at: r.scheduledAt, status: r.status })),
    undoable: rows.every((r) => r.status === "pending"),
  };
}

/** A row as it reads once moved to `at`: its local date and time, and re-armed to pending. */
export function movedRow(row: CalendarPostItem, at: Date): CalendarPostItem {
  const moved: CalendarPostItem = {
    ...row,
    scheduledAt: at.toISOString(),
    date: format(at, "yyyy-MM-dd"),
    startTime: format(at, "HH:mm:ss"),
  };
  if (!isDraftItem(row) && row.status !== "pending") {
    moved.status = "pending";
    moved.failureCode = null;
  }
  return moved;
}

/** The feed with the rows `ids` moved to `at` (the optimistic paint). */
export function applyMove(items: CalendarPostItem[], ids: string[], at: Date): CalendarPostItem[] {
  const set = new Set(ids);
  return items.map((it) => (set.has(it.id) ? movedRow(it, at) : it));
}

/** The feed with these rows put back as they were (a refused move's rollback). */
export function restoreRows(items: CalendarPostItem[], rows: CalendarPostItem[]): CalendarPostItem[] {
  const byId = new Map(rows.map((r) => [r.id, r]));
  return items.map((it) => byId.get(it.id) ?? it);
}
