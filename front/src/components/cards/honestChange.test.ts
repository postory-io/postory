import { describe, expect, it } from "vitest";

import { honestChange, MIN_POSTS_FOR_CHANGE } from "./honestChange";

// "X views 0 · −100%" read as a collapse; it is almost
// always an empty window or metrics not yet read.
describe("honestChange", () => {
  it("drops a change when either period is empty", () => {
    expect(honestChange(0, -100, 6)).toBeNull();
    expect(honestChange(40, null, 6)).toBeNull();
    expect(honestChange(40, Infinity, 6)).toBeNull();
    expect(honestChange(40, -12.5, 6)).toBe(-12.5);
  });

  // Two posts read "Views 285 −76%, Engagements 11 −81%".
  it("drops every change on fewer than MIN_POSTS_FOR_CHANGE posts", () => {
    expect(honestChange(285, -76, MIN_POSTS_FOR_CHANGE - 1)).toBeNull();
    expect(honestChange(285, -76, MIN_POSTS_FOR_CHANGE)).toBe(-76);
  });
});
