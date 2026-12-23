import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { loadMessages } from "./loadClientText";

const source = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), "loadClientText.ts"), "utf8");

describe("the catalogues a browser can load", () => {
  // A template's variable matches nested folders: `locales/${locale}.json` compiled every JSON under
  // `locales/` for the browser and took the prod build to 91% of its memory cap.
  it("has no import template straight under locales/", () => {
    expect(source).not.toMatch(/import\(`[^`]*locales\/\$\{/);
  });
});

describe("a handle in a right-to-left sentence", () => {
  it("is set apart, its @ with it, in Arabic and Hebrew alone", async () => {
    for (const locale of ["ar", "he"] as const) {
      const texts = await loadMessages(locale);
      expect(texts["post_card.replying_to"]).toContain("\u2068@{author}\u2069");
      expect(texts["composer.toast.publishing_to"]).toContain("\u2068{handle}\u2069");
    }
    expect((await loadMessages("de"))["post_card.replying_to"]).not.toMatch(/[\u2068\u2069]/);
  });
});
