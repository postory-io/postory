import postcss from "postcss";
import { describe, expect, it } from "vitest";

import cssLogical from "../../../scripts/css-logical.mjs";

/** The layout of the right-to-left languages hangs on this one step (scripts/css-logical.mjs). */
const turn = (css: string) => postcss([cssLogical()]).process(`a{${css}}`, { from: undefined }).css.slice(2, -1);

describe("css-logical", () => {
  it.each([
    ["margin-left: 4px", "margin-inline-start: 4px"],
    ["right: 0", "inset-inline-end: 0"],
    ["text-align: left", "text-align: start"],
    ["border-top-left-radius: 8px", "border-start-start-radius: 8px"],
    // Centred by a translate, which has no start: it stays where it is.
    ["left: 50%", "left: 50%"],
    ["left: 100%", "inset-inline-start: 100%"],
    // A shorthand with the same left and right says the same in both directions.
    ["padding: 1px 2px", "padding: 1px 2px"],
  ])("%s is %s", (css, turned) => {
    expect(turn(css)).toBe(turned);
  });

  it("splits a shorthand whose left and right differ, important ones too", () => {
    expect(turn("padding: 1px calc(2px + 1px) 3px var(--x, 4px) !important").replace(/\s/g, "")).toBe(
      "padding-top:1px!important;padding-inline-end:calc(2px+1px)!important;padding-bottom:3px!important;padding-inline-start:var(--x,4px)!important",
    );
  });
});
