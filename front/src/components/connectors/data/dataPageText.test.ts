import { describe, expect, it } from "vitest";
import { createIntl } from "react-intl";

import en from "@/locales/en.json";

import {
  countLabel,
  DATA_PAGE_TABS,
  effectiveDataTab,
  SEARCH_PLACEHOLDER,
  type CoverageNoun,
} from "./dataPageText";

const intl = createIntl({ locale: "en", messages: en });

/**
 * The tab the page shows decides the search placeholder and the refresh
 * action: a `?tab=followers` link (the follow graph is gone) opens Posts, so the
 * search box must read "Search posts…".
 */
describe("effectiveDataTab", () => {
  it("opens Posts for a tab the page does not have", () => {
    // An old `?tab=followers` link (the follow graph left with account health)
    // and `?tab=replies` (a refresh no longer reads the user's own replies).
    expect(effectiveDataTab("followers", DATA_PAGE_TABS)).toBe("posts");
    expect(effectiveDataTab("replies", DATA_PAGE_TABS)).toBe("posts");
    expect(intl.formatMessage(SEARCH_PLACEHOLDER[effectiveDataTab("followers", DATA_PAGE_TABS)])).toBe(
      "Search posts…",
    );
  });

  it("keeps Comments and Activity", () => {
    expect(effectiveDataTab("received_replies", DATA_PAGE_TABS)).toBe("received_replies");
    expect(effectiveDataTab("activity", DATA_PAGE_TABS)).toBe("activity");
  });
});

/** The page's words come from the catalogue: every message this module emits resolves in en. */
describe("Data page text", () => {
  const nouns: CoverageNoun[] = [
    "posts", "replies", "received_replies", "match", "unanswered", "answered", "failed",
  ];

  it("counts every noun from the catalogue, plural forms included", () => {
    for (const noun of nouns) {
      const id = `connectors.data.count.${noun}`;
      expect(en).toHaveProperty([id]);
    }
    expect(countLabel(intl, "posts", 1)).toBe("1 post");
    expect(countLabel(intl, "posts", 312)).toBe("312 posts");
  });
});
