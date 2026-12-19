import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, extname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

/**
 * What a user sees paints status in the chassis tokens, never a Tailwind
 * palette colour: warning `wait` (`text-wait-text`, `bg-wait/10`,
 * `border-wait/40`), problem `block`, done `run` (`text-run-text` for text and
 * icons). A palette colour carries its own `dark:` twin and drifts from the
 * theme; a token follows globals.css in both themes.
 *
 * The staff-only admin console follows the same palette: categorical tags are
 * neutral (`text-dim bg-panel border-line2`) or the accent, charts take
 * `--chart-1`…`--chart-5`. Out of scope: the ui-kit page.
 */
const SRC = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const SKIP = [/^app\/ui-kit\//];
const FAMILY =
  "red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|slate|gray|zinc|neutral|stone";
const PALETTE = new RegExp(
  String.raw`(?<![-\w])(?:[\w-]+:)*(?:bg|text|border(?:-[lrtbxy])?|ring|outline|fill|stroke|from|via|to|divide|decoration|shadow)-(?:${FAMILY})-\d{2,3}\b`,
  "g",
);

function* files(dir: string): Generator<string> {
  for (const name of readdirSync(dir)) {
    const path = resolve(dir, name);
    if (statSync(path).isDirectory()) yield* files(path);
    else if ([".tsx", ".ts", ".css"].includes(extname(name)) && !name.includes(".test.")) yield path;
  }
}

describe("no Tailwind palette colour", () => {
  it("paints status with the chassis tokens", () => {
    const hits: string[] = [];
    for (const path of files(SRC)) {
      const rel = relative(SRC, path);
      if (SKIP.some((re) => re.test(rel))) continue;
      readFileSync(path, "utf8").split("\n").forEach((line, i) => {
        for (const m of line.matchAll(PALETTE)) hits.push(`${rel}:${i + 1}: ${m[0]}`);
      });
    }
    expect(hits, "a palette colour: use wait / block / run tokens").toEqual([]);
  });
});
