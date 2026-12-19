// front/src/app/[lang]/(protected)/calendar/_lib/calendarViews.test.ts
// Pure-logic tests for the calendar view<->URL slug mapping. The mapping is
// deliberately NOT the identity for one view: internal "posts" (the list mode)
// is URL "list". A silent swap here sends users to the wrong tab, so the
// round-trip and that pair are pinned explicitly.
import { describe, expect, it } from "vitest";

import { readableError, scopeOf, URL_TO_VIEW, VIEW_TO_URL } from "./types";

describe("calendar view/url mapping", () => {
  it("round-trips every internal view through VIEW_TO_URL then URL_TO_VIEW", () => {
    for (const view of Object.keys(VIEW_TO_URL) as Array<keyof typeof VIEW_TO_URL>) {
      expect(URL_TO_VIEW[VIEW_TO_URL[view]]).toBe(view);
    }
  });

  it("keeps the list<->posts pair exactly and has no plan view", () => {
    expect(URL_TO_VIEW["list"]).toBe("posts");
    expect(VIEW_TO_URL["posts"]).toBe("list");
    expect(URL_TO_VIEW["plan"]).toBeUndefined();
  });

  it("has URL_TO_VIEW keys that cover the VIEW_TO_URL slug set, plus only the retired Today's legacy slug", () => {
    const urlKeys = new Set(Object.keys(URL_TO_VIEW));
    const viewSlugs = new Set([...Object.values(VIEW_TO_URL), "today"]);
    expect(urlKeys).toEqual(viewSlugs);
  });
});

describe("scopeOf", () => {
  it("maps null to 'all' and passes ids (incl. empty string) through", () => {
    expect(scopeOf(null)).toBe("all");
    expect(scopeOf("uuid")).toBe("uuid");
    expect(scopeOf("")).toBe("");
  });
});

describe("readableError", () => {
  it("extracts a message from Error/string and falls back otherwise", () => {
    expect(readableError(new Error("x"))).toBe("x");
    expect(readableError("x")).toBe("x");
    expect(readableError({})).toBe("Something went wrong");
    expect(readableError(null)).toBe("Something went wrong");
  });
});
