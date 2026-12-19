import { describe, expect, it } from "vitest";

import { peekPlacement, PEEK_MIN_WIDTH, type Box } from "./peekPlacement";

/** The calendar's visible area at 1440 with Channels open: right of the panel, under the header. */
const CAL: Box = { left: 357, right: 1430, top: 120, bottom: 990 };
const card = (left: number, width: number, top = 300, height = 120): Box => ({
  left,
  right: left + width,
  top,
  bottom: top + height,
});

describe("peekPlacement", () => {
  it("opens beside a Week card where that side has room, right first", () => {
    expect(peekPlacement(card(430, 132), CAL, 1440)).toEqual({ side: "right", align: "start" });
    // The last column: no room on the right, so the left.
    expect(peekPlacement(card(1280, 132), CAL, 1440)).toEqual({ side: "left", align: "start" });
  });

  it("a Day card wider than the peek opens below it, at its start — never beside it, off the window", () => {
    // Case: a wide Day card's peek opened left, under the Channels panel.
    expect(peekPlacement(card(420, 980), CAL, 1440)).toEqual({ side: "bottom", align: "start" });
  });

  it("opens above when below has less room than above", () => {
    expect(peekPlacement(card(420, 980, 800, 150), CAL, 1440)).toEqual({ side: "top", align: "start" });
  });

  it("a narrow card with no room on either side opens below or above", () => {
    const tight: Box = { left: 100, right: 100 + 132 + PEEK_MIN_WIDTH - 1, top: 0, bottom: 900 };
    expect(peekPlacement(card(100 + PEEK_MIN_WIDTH / 2, 132), tight, 1280).side).toMatch(/^(bottom|top)$/);
  });

  it("a tall multi-account Day card with room beside it opens there, not squeezed above or below", () => {
    // Day's grid in columns: a card on X, Threads and Bluesky spans the view, the column beside it is free.
    expect(peekPlacement(card(380, 480, 130, 840), CAL, 1440)).toEqual({ side: "right", align: "start" });
  });

  it("a card that leaves no side room has the panel laid over it, from its visible top", () => {
    // A full-width Day card taller than the view, its top scrolled above it.
    const p = peekPlacement(card(380, 1040, 60, 1000), CAL, 1440);
    expect(p.side).toBe("bottom");
    // The panel starts 8px under the calendar's visible top: 1060 + offset = 128.
    expect(p.overlay).toEqual({ sideOffset: 128 - 1060 });
  });

  it("at 390 a tall multi-account card opens over itself, centred — no side has room", () => {
    const phone: Box = { left: 0, right: 390, top: 60, bottom: 844 };
    const p = peekPlacement(card(16, 358, 120, 640), phone, 390);
    expect(p).toEqual({ side: "bottom", align: "center", overlay: { sideOffset: 128 - 760 } });
    // A short one still opens under it.
    expect(peekPlacement(card(16, 358, 120, 160), phone, 390)).toEqual({ side: "bottom", align: "center" });
  });

  it("a phone opens it under the card, centred", () => {
    expect(peekPlacement(card(16, 358), { left: 0, right: 390, top: 60, bottom: 844 }, 390)).toEqual({
      side: "bottom",
      align: "center",
    });
  });
});
