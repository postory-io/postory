import { describe, expect, it } from "vitest";

import { fabOverlapsBar } from "./AddFab";

// The button's column: 24px from the right edge, 48px wide, plus a 12px gap = 84px.
describe("fabOverlapsBar", () => {
  it("is false when nothing floats", () => {
    expect(fabOverlapsBar(null)).toBe(false);
  });

  it("is false when the bar ends left of the button's column and gap (wide window)", () => {
    expect(fabOverlapsBar(300)).toBe(false);
    expect(fabOverlapsBar(84)).toBe(false);
  });

  it("is true when the bar reaches into the gap or the column (narrow window)", () => {
    expect(fabOverlapsBar(83)).toBe(true);
    expect(fabOverlapsBar(16)).toBe(true);
  });
});
