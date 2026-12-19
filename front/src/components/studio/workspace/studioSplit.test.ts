/**
 * Where the Studio's work column docks: from a 1440px window
 * while the chat's row keeps the chat ~670px beside the 480px column. At 1440 the
 * column covered the chat as a sheet after every turn; with the Chats rail pinned
 * a docked column there would leave a ~595px chat.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { studioSplitFits } from "./studioSplit";

function windowAt(px: number) {
  vi.spyOn(window, "matchMedia").mockImplementation(((q: string) => {
    const m = /min-width:\s*([\d.]+)(px|rem)/.exec(q);
    const min = m ? Number(m[1]) * (m[2] === "rem" ? 16 : 1) : Infinity;
    return { matches: px >= min, media: q, addEventListener() {}, removeEventListener() {} };
  }) as never);
}

function row(width: number): Element {
  const el = document.createElement("div");
  el.getBoundingClientRect = () => ({ width }) as DOMRect;
  return el;
}

afterEach(() => vi.restoreAllMocks());

describe("studioSplitFits", () => {
  it("docks at 1440 with the rail collapsed (a ~1340px row)", () => {
    windowAt(1440);
    expect(studioSplitFits(row(1338))).toBe(true);
  });

  it("keeps the sheet at 1440 with the rail pinned (a ~1075px row)", () => {
    windowAt(1440);
    expect(studioSplitFits(row(1074))).toBe(false);
  });

  it("docks from 1536 with the rail pinned, as at 2xl before", () => {
    windowAt(1536);
    expect(studioSplitFits(row(1170))).toBe(true);
  });

  it("never docks below 1440, however wide the row", () => {
    windowAt(1366);
    expect(studioSplitFits(row(1270))).toBe(false);
  });

  it("finds the page's marked row, and judges an unlaid row by the window alone", () => {
    windowAt(1440);
    const marked = row(1074);
    marked.setAttribute("data-studio-split", "");
    document.body.appendChild(marked);
    expect(studioSplitFits()).toBe(false);
    marked.remove();
    expect(studioSplitFits(document.createElement("div"))).toBe(true);
  });
});
