import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext";
import { getAccountSlots } from "@/services/accountSlots";

import { calendarPostItem } from "@/test/factories/calendar";
import { deferredQueue } from "@/test/support/deferred";

import { calendarDayCells, renderedDayItems } from "./calendarDayCells";
import { mergeFreeSlots, nextFreeSlot, useNextFreeSlots } from "./queueSlots";

vi.mock("@/services/accountSlots", () => ({ getAccountSlots: vi.fn() }));

describe("mergeFreeSlots", () => {
  const NOW = new Date("2027-01-14T08:00:00Z");
  // Free is the server's answer (the pace's gap and daily cap counted); the
  // calendar merges the accounts' lists and drops what has gone by meanwhile.
  it("one slot per instant with every account it is free on, soonest first", () => {
    const out = mergeFreeSlots(
      { c1: ["2027-01-15T10:30:00Z", "2027-01-15T09:00:00Z"], c2: ["2027-01-15T10:30:00Z"] },
      NOW,
    );
    expect(out.map((s) => [s.at.toISOString(), s.connectionIds])).toEqual([
      ["2027-01-15T09:00:00.000Z", ["c1"]],
      ["2027-01-15T10:30:00.000Z", ["c1", "c2"]],
    ]);
  });

  it("a slot gone by since the read, or an account not read yet, is not drawn", () => {
    expect(mergeFreeSlots({ c1: ["2027-01-14T07:59:00Z"], c2: undefined }, NOW)).toEqual([]);
  });
});

describe("renderedDayItems", () => {
  it("counts what Today's Day draws — its Tomorrow too — and never a neighbour it read for an edge", () => {
    const today = calendarPostItem({ id: "t", date: "2027-01-14", startTime: "09:00:00" });
    const tomorrow = calendarPostItem({ id: "n", date: "2027-01-15", startTime: "09:00:00", status: "failed" });
    const yesterday = calendarPostItem({ id: "y", date: "2027-01-13", startTime: "22:00:00" });
    const cells = calendarDayCells("2027-01-14", true, false);
    expect(renderedDayItems([today, tomorrow, yesterday], cells).map((i) => i.id)).toEqual(["t", "n"]);
    // Another day, no tail: that day alone.
    expect(renderedDayItems([today, tomorrow], calendarDayCells("2027-01-14", false)).map((i) => i.id)).toEqual(["t"]);
  });
});

// The Studio card's "Queue · Tue 9:30" reads each account's next slot, again
// once a post was placed (the slot it took is gone).
describe("useNextFreeSlots", () => {
  it("reads each account's next slot once, and again for a new version", async () => {
    const read = vi.mocked(getAccountSlots);
    read.mockReset();
    read.mockImplementation(async (id) => ({ upcoming: [id === "a" ? "2027-01-15T09:00:00Z" : "2027-01-15T14:00:00Z"] }) as never);
    const { result, rerender } = renderHook(({ version }) => useNextFreeSlots(["a", "b"], version), { initialProps: { version: 0 } });
    await waitFor(() => expect(result.current).toEqual({ a: "2027-01-15T09:00:00Z", b: "2027-01-15T14:00:00Z" }));
    rerender({ version: 0 });
    expect(read).toHaveBeenCalledTimes(2);
    read.mockImplementation(async () => ({ upcoming: ["2027-01-16T09:00:00Z"] }) as never);
    rerender({ version: 1 });
    await waitFor(() => expect(result.current).toEqual({ a: "2027-01-16T09:00:00Z", b: "2027-01-16T09:00:00Z" }));
    expect(read).toHaveBeenCalledTimes(4);
  });

  it("answers null for an account whose read failed", async () => {
    vi.mocked(getAccountSlots).mockReset().mockRejectedValue(new Error("down"));
    const { result } = renderHook(() => useNextFreeSlots(["a"]));
    await waitFor(() => expect(result.current).toEqual({ a: null }));
  });

  // A list of drafts on one account asked for its slots once per card.
  describe("a list of cards on one account", () => {
    const slotsAt = (at: string) => ({ upcoming: [at] }) as never;
    const held = () => {
      const pending = deferredQueue<Awaited<ReturnType<typeof getAccountSlots>>>();
      vi.mocked(getAccountSlots).mockReset().mockImplementation(() => pending.next());
      return pending;
    };
    /** Two cards, each reading again after a placement as the list card does. */
    const cards = () => [0, 1].map(() => renderHook(({ placed }) => useNextFreeSlots(["a"], placed), { initialProps: { placed: 0 } }));

    it("shares the read on its way, and reads again once it is in", async () => {
      const pending = held();
      const [first, second] = cards();
      expect(getAccountSlots).toHaveBeenCalledTimes(1);
      await act(async () => pending.at(0).resolve(slotsAt("2027-01-15T09:00:00Z")));
      expect(first.result.current).toEqual({ a: "2027-01-15T09:00:00Z" });
      expect(second.result.current).toEqual({ a: "2027-01-15T09:00:00Z" });

      const later = renderHook(() => useNextFreeSlots(["a"]));
      expect(getAccountSlots).toHaveBeenCalledTimes(2);
      await act(async () => pending.at(1).resolve(slotsAt("2027-01-16T09:00:00Z")));
      expect(later.result.current).toEqual({ a: "2027-01-16T09:00:00Z" });
    });

    it("never hands a read begun before a placement to a card that reads after it", async () => {
      const pending = held();
      const both = cards();
      act(() => {
        window.dispatchEvent(new Event(PUBLISH_BATCH_FINISHED_EVENT));
        for (const card of both) card.rerender({ placed: 1 });
      });
      expect(getAccountSlots).toHaveBeenCalledTimes(2);
      await act(async () => pending.at(0).resolve(slotsAt("2027-01-15T09:00:00Z")));
      // The old one settling leaves the new one shared still.
      const late = renderHook(() => useNextFreeSlots(["a"]));
      expect(getAccountSlots).toHaveBeenCalledTimes(2);
      await act(async () => pending.at(1).resolve(slotsAt("2027-01-16T09:00:00Z")));
      for (const card of [...both, late]) expect(card.result.current).toEqual({ a: "2027-01-16T09:00:00Z" });
    });

    it("Quick Reschedule's own read stays fresh beside it", async () => {
      const pending = held();
      cards();
      const next = nextFreeSlot("a");
      expect(getAccountSlots).toHaveBeenCalledTimes(2);
      await act(async () => {
        pending.at(0).resolve(slotsAt("2099-01-15T09:00:00Z"));
        pending.at(1).resolve(slotsAt("2099-01-16T09:00:00Z"));
      });
      expect((await next)?.toISOString()).toBe("2099-01-16T09:00:00.000Z");
    });
  });
});
