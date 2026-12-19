import { describe, expect, it } from "vitest";

import {
  answerDisplayText,
  parentQuoteDisplayText,
  receivedReplyDisplayText,
} from "./receivedReplyText";

describe("parentQuoteDisplayText", () => {
  it("strips a reply parent's leading auto-mentions, by author when known", () => {
    const text = "@maker_builds Yeah. What's your project and MRR?";
    expect(parentQuoteDisplayText(text, "reply")).toBe("Yeah. What's your project and MRR?");
    expect(parentQuoteDisplayText("@a @b\nsure", "reply")).toBe("sure");
    expect(parentQuoteDisplayText(text, "reply", "maker_builds")).toBe("Yeah. What's your project and MRR?");
    expect(parentQuoteDisplayText(text, "reply", "someone_else")).toBe(text);
  });

  it("leaves posts, mid-text mentions and mention-only text alone", () => {
    expect(parentQuoteDisplayText("@elonmusk look at this", "post")).toBe("@elonmusk look at this");
    expect(parentQuoteDisplayText("ask @maker_builds too", "reply")).toBe("ask @maker_builds too");
    expect(parentQuoteDisplayText("@maker_builds ", "reply")).toBe("@maker_builds ");
    expect(parentQuoteDisplayText(null, "reply")).toBeNull();
  });
});

describe("receivedReplyDisplayText", () => {
  it("drops the leading mentions X adds when they include the account's handle", () => {
    expect(receivedReplyDisplayText("@jane_roe Posting one tweet pays $100.", "jane_roe"))
      .toBe("Posting one tweet pays $100.");
    // The whole leading run goes, case-insensitively, whatever position the handle holds.
    expect(receivedReplyDisplayText("@someone @Jane_Roe\nnice", "jane_roe")).toBe("nice");
  });

  it("keeps mentions the author wrote", () => {
    // A leading run without the account's handle is the author's own words.
    expect(receivedReplyDisplayText("@elonmusk look at this", "jane_roe")).toBe("@elonmusk look at this");
    // Mentions in the middle always stay.
    expect(receivedReplyDisplayText("@jane_roe ask @maker_builds too", "jane_roe"))
      .toBe("ask @maker_builds too");
  });

  it("never empties a row that is only mentions", () => {
    expect(receivedReplyDisplayText("@jane_roe ", "jane_roe")).toBe("@jane_roe ");
    expect(receivedReplyDisplayText(null, "jane_roe")).toBeNull();
  });
});

describe("answerDisplayText", () => {
  it("drops the leading mention of the author being answered", () => {
    expect(answerDisplayText("@sam_writes42 Hey, yes, I use several channels", "sam_writes42"))
      .toBe("Hey, yes, I use several channels");
    expect(answerDisplayText("@sam_writes42 thanks", null)).toBe("@sam_writes42 thanks");
  });
});
