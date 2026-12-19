import { describe, expect, it } from "vitest";

import { archivedItem, calendarPostItem, draftItem } from "@/test/factories/calendar";
import { toGroupItem } from "@/lib/calendarGroups";

import {
  applyMove,
  canMoveItem,
  dropTime,
  moveBlock,
  movableRows,
  planMove,
  restoreRows,
  slotOf,
  snapMinute,
  stepTime,
  wallInstant,
  wallTime,
} from "./dropTime";

/** Thu 2027-01-14, 14:20 local. */
const NOW = new Date(2027, 0, 14, 14, 20);
const local = (d: Date) => `${d.toDateString()} ${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;

describe("snapMinute", () => {
  it("picks the quarter the pointer is in", () => {
    expect(snapMinute(0, 80)).toBe(0);
    expect(snapMinute(19, 80)).toBe(0);
    expect(snapMinute(20, 80)).toBe(15);
    expect(snapMinute(41, 80)).toBe(30);
    expect(snapMinute(79, 80)).toBe(45);
  });

  it("clamps outside the cell and a cell with no height", () => {
    expect(snapMinute(-5, 80)).toBe(0);
    expect(snapMinute(500, 80)).toBe(45);
    expect(snapMinute(30, 0)).toBe(0);
    expect(snapMinute(Number.NaN, 80)).toBe(0);
  });
});

describe("dropTime", () => {
  it("an hour cell takes its hour and the snapped minute", () => {
    const r = dropTime({ date: "2027-01-15", hour: 9 }, { minute: 30, now: NOW });
    expect(r.past).toBe(false);
    expect(local(r.at)).toBe("Fri Jan 15 2027 9:30");
  });

  it("an hour wholly gone refuses", () => {
    expect(dropTime({ date: "2027-01-14", hour: 13 }, { minute: 45, now: NOW }).past).toBe(true);
    expect(dropTime({ date: "2027-01-13", hour: 20 }, { now: NOW }).past).toBe(true);
  });

  it("the current hour's gone quarter is past: never bumped to a time the user did not pick", () => {
    const r = dropTime({ date: "2027-01-14", hour: 14 }, { minute: 0, now: NOW });
    expect(r.past).toBe(true);
    expect(local(r.at)).toBe("Thu Jan 14 2027 14:00");
  });

  it("the current hour's quarter still ahead is kept", () => {
    const r = dropTime({ date: "2027-01-14", hour: 14 }, { minute: 45, now: NOW });
    expect(local(r.at)).toBe("Thu Jan 14 2027 14:45");
  });

  it("a Month day keeps the card's time of day", () => {
    const r = dropTime({ date: "2027-01-20", hour: null }, { keepTime: "08:05:00", now: NOW });
    expect(r.past).toBe(false);
    expect(local(r.at)).toBe("Wed Jan 20 2027 8:05");
  });

  it("a Month day without a time lands at noon", () => {
    expect(local(dropTime({ date: "2027-01-20", hour: null }, { now: NOW }).at)).toBe("Wed Jan 20 2027 12:00");
  });

  it("today in Month with a time already gone moves up to the next valid slot", () => {
    const r = dropTime({ date: "2027-01-14", hour: null }, { keepTime: "09:00:00", now: NOW });
    expect(r.past).toBe(false);
    expect(local(r.at)).toBe("Thu Jan 14 2027 14:25");
  });

  it("a past Month day refuses", () => {
    expect(dropTime({ date: "2027-01-13", hour: null }, { keepTime: "23:00:00", now: NOW }).past).toBe(true);
  });
});

describe("keyboard steps", () => {
  const at = new Date(2027, 0, 14, 9, 0);
  it("arrows move a quarter or a day", () => {
    expect(local(stepTime(at, "ArrowDown")!.at)).toBe("Thu Jan 14 2027 9:15");
    expect(local(stepTime(at, "ArrowUp")!.at)).toBe("Thu Jan 14 2027 8:45");
    expect(local(stepTime(at, "ArrowRight")!.at)).toBe("Fri Jan 15 2027 9:00");
    expect(local(stepTime(at, "ArrowLeft")!.at)).toBe("Wed Jan 13 2027 9:00");
    expect(stepTime(at, "a")).toBeNull();
  });

  it("an off-grid time is kept until an arrow moves it, then lands on the grid", () => {
    const off = new Date(2027, 0, 14, 9, 7, 30);
    expect(local(stepTime(off, "ArrowUp")!.at)).toBe("Thu Jan 14 2027 9:00");
    expect(local(stepTime(off, "ArrowDown")!.at)).toBe("Thu Jan 14 2027 9:15");
    expect(stepTime(off, "ArrowRight")!.at.getTime()).toBe(new Date(2027, 0, 15, 9, 7, 30).getTime());
  });

  it("steps by real time, so an autumn repeated hour keeps its instant", () => {
    const at = new Date("2027-10-31T01:30:00Z");
    expect(stepTime(at, "ArrowDown")!.at.toISOString()).toBe("2027-10-31T01:45:00.000Z");
    expect(stepTime(at, "ArrowUp")!.at.toISOString()).toBe("2027-10-31T01:15:00.000Z");
  });

  it("names the slot a time falls in", () => {
    expect(slotOf(new Date(2027, 0, 14, 9, 45), false)).toEqual({ date: "2027-01-14", hour: 9 });
    expect(slotOf(new Date(2027, 0, 14, 9, 45), true)).toEqual({ date: "2027-01-14", hour: null });
  });
});

describe("clock changes", () => {
  it("an autumn wall time that happens twice keeps the occurrence on the card's side of the change", () => {
    // 00:30Z and 01:30Z: one wall time twice where the clocks go back at 01:00Z (Warsaw 02:30, Kyiv 03:30).
    const summer = new Date("2027-10-31T00:30:00Z");
    const winter = new Date("2027-10-31T01:30:00Z");
    const repeated = summer.getHours() === winter.getHours() && summer.getMinutes() === winter.getMinutes();
    if (!repeated) {
      // Not a zone with that change: the wall time is its one instant.
      expect(wallInstant("2027-10-31", 2, 30, winter)?.getTime()).toBe(new Date(2027, 9, 31, 2, 30).getTime());
      return;
    }
    // The repeated wall time in the suite's zone (Warsaw 02:30, Kyiv 03:30).
    const [hour, minute] = [winter.getHours(), winter.getMinutes()];
    expect(wallInstant("2027-10-31", hour, minute, winter)?.toISOString()).toBe(winter.toISOString());
    expect(wallInstant("2027-10-31", hour, minute, summer)?.toISOString()).toBe(summer.toISOString());
    // A pointer drop back on the card's own quarter is the card's own instant: no move.
    const at = dropTime({ date: "2027-10-31", hour }, { minute, now: NOW, ref: winter }).at;
    expect(at.toISOString()).toBe(winter.toISOString());
  });

  it("a wall time is its own instant, or null when the clocks skip it", () => {
    expect(wallTime("2027-01-14", 9, 30)?.getTime()).toBe(new Date(2027, 0, 14, 9, 30).getTime());
    // Wherever the suite runs, a time that does not round-trip is no time.
    const probe = new Date(2027, 2, 28, 2, 30);
    expect(wallTime("2027-03-28", 2, 30) === null).toBe(probe.getHours() !== 2);
  });
});

describe("what moves", () => {
  const at = new Date(2027, 0, 16, 10, 15);

  it("drafts, pending rows and settled unpublished ones move; reminded, publishing and published never", () => {
    for (const status of ["pending", "failed", "cancelled", "skipped"] as const) {
      expect(canMoveItem(calendarPostItem({ status }))).toBe(true);
    }
    // Its reminder went out: the composer picks a new time.
    expect(canMoveItem(calendarPostItem({ status: "reminded" }))).toBe(false);
    expect(moveBlock(calendarPostItem({ status: "reminded" }))).toBe("reminded");
    expect(canMoveItem(calendarPostItem({ status: "publishing" }))).toBe(false);
    expect(canMoveItem(calendarPostItem({ status: "published" }))).toBe(false);
    expect(canMoveItem(calendarPostItem({ status: "failed", delivery: "direct" }))).toBe(false);
    expect(canMoveItem(draftItem())).toBe(true);
    // An archived post has no delivery to retime and is no draft to re-date.
    expect(canMoveItem(archivedItem())).toBe(false);
    expect(moveBlock(archivedItem())).toBe("archived");
    expect(planMove(archivedItem(), new Date("2099-01-01T09:00:00Z"))).toBeNull();
  });

  const T = "2027-01-15T09:00:00.000Z";
  const r = (id: string, o: Parameters<typeof calendarPostItem>[0] = {}) =>
    calendarPostItem({ id, postId: "p", scheduledAt: T, ...o });

  it("a group with a pending row moves exactly its pending rows; every other row stays put", () => {
    const group = toGroupItem([
      r("a"),
      r("rm", { status: "pending", mode: "reminder" }),
      r("m", { status: "reminded" }),
      r("b", { status: "failed" }),
      r("x", { status: "cancelled" }),
      r("s", { status: "skipped" }),
      r("c", { status: "published" }),
    ]);
    expect(planMove(group, at)).toEqual({
      kind: "rows",
      postId: "p",
      ids: ["a", "rm"],
      to: at.toISOString(),
      from: [
        { id: "a", at: T, status: "pending" },
        { id: "rm", at: T, status: "pending" },
      ],
      undoable: true,
    });
  });

  it("a group with no pending row never moves a settled sibling in its place (Codex, A)", () => {
    const approved = { clientKind: "ai_app" as const, clientLabel: "Claude" };
    // An approved reminded X row and a cancelled Bluesky row: never a Bluesky auto-publish.
    const remindedApproved = toGroupItem([
      r("x", { status: "reminded", approvedDelivery: approved }),
      r("b", { status: "cancelled" }),
    ]);
    expect(movableRows(remindedApproved)).toEqual([]);
    expect(planMove(remindedApproved, at)).toBeNull();
    expect(moveBlock(remindedApproved)).toBe("approved");
    const publishedCancelled = toGroupItem([r("x", { status: "published" }), r("b", { status: "cancelled" })]);
    expect(planMove(publishedCancelled, at)).toBeNull();
    expect(moveBlock(publishedCancelled)).toBe("published");
    const remindedCancelled = toGroupItem([r("x", { status: "reminded" }), r("b", { status: "cancelled" })]);
    expect(planMove(remindedCancelled, at)).toBeNull();
    expect(moveBlock(remindedCancelled)).toBe("reminded");
    // A settled group with one approved row re-arms nothing.
    const failedApproved = toGroupItem([r("f", { status: "failed", approvedDelivery: approved }), r("b", { status: "cancelled" })]);
    expect(planMove(failedApproved, at)).toBeNull();
    expect(moveBlock(failedApproved)).toBe("approved");
  });

  it("a scheduled group never re-arms its cancelled sibling (the filter path agrees)", () => {
    const pending = r("x1");
    const cancelled = r("b1", { status: "cancelled" });
    expect(movableRows(toGroupItem([pending, cancelled])).map((row) => row.id)).toEqual(["x1"]);
    // Under the Scheduled chip the card holds the pending row alone: the same row moves.
    expect(movableRows(pending).map((row) => row.id)).toEqual(["x1"]);
  });

  it("a group with nothing going out re-arms its settled rows (the explicit re-arm), with no Undo", () => {
    const plan = planMove(toGroupItem([r("b", { status: "failed" }), r("x", { status: "cancelled" })]), at);
    expect(plan).toMatchObject({ ids: ["b", "x"], undoable: false });
  });

  it("pending rows alone offer Undo", () => {
    expect(planMove(toGroupItem([r("a"), r("b")]), at)).toMatchObject({ undoable: true });
  });

  it("a settled row frozen on copy approved in an AI app does not move: the composer reviews its copy", () => {
    const approved = { clientKind: "ai_app" as const, clientLabel: "Claude" };
    const failed = r("f", { status: "failed", approvedDelivery: approved });
    expect(canMoveItem(failed)).toBe(false);
    expect(moveBlock(failed)).toBe("approved");
    // Pending, it only changes its time: it moves.
    expect(canMoveItem(r("p1", { approvedDelivery: approved }))).toBe(true);
    expect(moveBlock(r("pub", { status: "published" }))).toBe("published");
  });

  it("a draft moves its event date", () => {
    const d = draftItem({ postId: "p9", scheduledAt: "2027-01-15T09:00:00.000Z" });
    expect(planMove(d, at)).toEqual({
      kind: "draft",
      postId: "p9",
      ids: [d.id],
      to: at.toISOString(),
      from: "2027-01-15T09:00:00.000Z",
      undoable: true,
    });
  });

  it("a published card plans nothing", () => {
    expect(planMove(calendarPostItem({ status: "published" }), at)).toBeNull();
  });

  it("the optimistic paint moves the rows, re-arms a failed one, and the rollback restores it", () => {
    const failed = calendarPostItem({ id: "f", status: "failed", failureCode: "rate_limited" });
    const other = calendarPostItem({ id: "o" });
    const moved = applyMove([failed, other], ["f"], at);
    expect(moved[0]).toMatchObject({
      date: "2027-01-16",
      startTime: "10:15:00",
      scheduledAt: at.toISOString(),
      status: "pending",
      failureCode: null,
    });
    expect(moved[1]).toBe(other);
    expect(restoreRows(moved, [failed])[0]).toBe(failed);
  });
});
