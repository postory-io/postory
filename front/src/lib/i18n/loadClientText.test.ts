import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const source = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), "loadClientText.ts"), "utf8");

describe("the catalogues a browser can load", () => {
  // A template's variable matches nested folders: `locales/${locale}.json` compiled every JSON under
  // `locales/` for the browser and took the prod build to 91% of its memory cap.
  it("has no import template straight under locales/", () => {
    expect(source).not.toMatch(/import\(`[^`]*locales\/\$\{/);
  });
});
