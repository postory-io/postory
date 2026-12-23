import { describe, expect, it } from "vitest";

import { makeSiteText } from "./siteText";

describe("a right-to-left language", () => {
  const { t, tx, headTx } = makeSiteText("ar", { "Size {size}, from {price}": "المقاس {size}، من {price}", "1080 × 1350 px": "1080 × 1350 بكسل" });

  it("keeps a price and a size in their own order inside a sentence", () => {
    expect(t("Size {size}, from {price}", { size: "1080 × 1350", price: "$19.99" })).toBe("المقاس ⁦1080 × 1350⁩، من ⁦$19.99⁩");
    expect(tx({ size: "1080 × 1350 px" })).toEqual({ size: "⁦1080 × 1350⁩ بكسل" });
  });

  it("puts no invisible mark in a page's head", () => {
    expect(headTx({ title: t("1080 × 1350 px") })).toEqual({ title: "1080 × 1350 بكسل" });
    expect(makeSiteText("fr", {}).t("$19.99")).toBe("$19.99");
  });
});

describe("a counted line", () => {
  const { t } = makeSiteText("uk", {
    "{n} credits": "{n, plural, one {# кредит} few {# кредити} many {# кредитів} other {# кредиту}}",
    "On X, {n} posts, then {m} credits.": "В X {n, plural, one {# пост} few {# пости} many {# постів} other {# поста}}, далі {m, plural, one {# кредит} few {# кредити} many {# кредитів} other {# кредиту}}.",
  });

  it.each([[1, "1 кредит"], [3, "3 кредити"], [5, "5 кредитів"], [20, "20 кредитів"], [21, "21 кредит"], [23, "23 кредити"]])("%i takes its form", (n, text) => {
    expect(t("{n} credits", { n })).toBe(text);
  });

  it("reads a number already written for the page, and two in one line", () => {
    expect(t("{n} credits", { n: "1 003" })).toBe("1 003 кредити");
    expect(t("On X, {n} posts, then {m} credits.", { n: "300", m: "3" })).toBe("В X 300 постів, далі 3 кредити.");
  });
});
