import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";

import { PUBLIC_ONLY_TEXT, sharesPublicOnly } from "./publicOnlyText";

describe("publicOnlyText", () => {
  it("names TikTok alone as a network that shares only public posts", () => {
    expect(sharesPublicOnly("tiktok")).toBe(true);
    expect(sharesPublicOnly("threads")).toBe(false);
    expect(sharesPublicOnly(null)).toBe(false);
  });

  it("emits ids the catalogue holds, English as its default", () => {
    for (const message of Object.values(PUBLIC_ONLY_TEXT)) {
      expect((en as Record<string, string>)[message.id]).toBe(message.defaultMessage);
    }
  });
});
