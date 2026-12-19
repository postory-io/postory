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
