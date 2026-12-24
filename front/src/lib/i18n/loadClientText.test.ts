import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { PREFIXED_LOCALES } from "./config";
import { loadMessages } from "./loadClientText";

const source = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), "loadClientText.ts"), "utf8");

describe("the catalogues a browser can load", () => {
  // Turbopack takes the first file a template in `new URL()` matches: every language would be drawn in Arabic.
  it("names every file in full, each language its own", () => {
    expect(source).not.toMatch(/new URL\((?!")/);
    for (const locale of PREFIXED_LOCALES) {
      const block = source.match(new RegExp(`\\n  ${locale}: \\{([^}]*)\\}`))?.[1] ?? "";
      expect([...block.matchAll(/(\w+): \(\) => new URL\("([^"]+)"/g)].map(([, kind, file]) => [kind, file]), locale).toEqual([
        ["app", `../../locales/${locale}.json`],
        ["public", `../../locales/public/${locale}.json`],
        ["site", `../../locales/public/site/${locale}.json`],
      ]);
    }
  });

  // Compiled as modules, the languages' files held ~0.5 GiB of the prod build's memory.
  it("compiles no language's file as a module", () => {
    expect(source).not.toMatch(/import\([^)]*locales\//);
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
