import { afterEach, describe, expect, it, vi } from "vitest";
import { formatList } from "./formatList";

afterEach(() => vi.restoreAllMocks());

describe("formatList", () => {
  it("joins in the page's language", () => {
    expect(formatList("de", ["X", "Threads", "Discord"])).toBe("X, Threads und Discord");
    expect(formatList("en", ["1", "2"], { type: "disjunction" })).toBe("1 or 2");
  });

  it("drops the direction marks Safari adds, so the server's text matches", () => {
    const server = formatList("ar", ["X", "Threads"]);
    vi.spyOn(Intl.ListFormat.prototype, "format").mockReturnValue("\u2068X\u2069 و\u2068Threads\u2069");
    expect(formatList("ar", ["X", "Threads"])).toBe(server);
  });
});
