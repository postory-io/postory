/**
 * No sparkle "AI" icon anywhere in the app or the site — lucide's Sparkle(s) / WandSparkles, react-icons'
 * *Sparkle* / *Stars* / MdAutoAwesome* (again 12-07: "…").
 * The ban lived only in prose and comments,
 * and two were added again on 12-07: it is held here, over every source file.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, test } from "vitest";

const SRC = join(__dirname, "..", "..");
const SOURCE = /\.(tsx?|jsx?)$/;
const SKIP = /(\.test\.|\.spec\.|\/types\/api\.generated\.ts$)/;
/** An imported icon whose name is a sparkle, stars or auto-awesome glyph. */
const BANNED = /\b(?:Lu|Ri|Md|Hi|Bs|Pi|Tb|Fa|Io|Gi)?\w*(?:Sparkle|Sparkles|Sparkling|AutoAwesome)\w*\b|\b(?:Ri|Bs|Hi|Pi|Tb)Stars\w*\b|\bWandSparkles\b/;
const IMPORT = /import\s*(?:type\s*)?\{([^}]*)\}\s*from\s*["'](?:lucide-react|react-icons\/[\w-]+|@\/components\/ui\/reactIconsSubset)["']/g;

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (name === "node_modules" || name.startsWith(".")) return [];
    return statSync(path).isDirectory() ? files(path) : SOURCE.test(name) && !SKIP.test(path) ? [path] : [];
  });
}

describe("no sparkle icons", () => {
  test("no source file imports a sparkle, stars or auto-awesome icon", () => {
    const found: string[] = [];
    for (const path of files(SRC)) {
      const text = readFileSync(path, "utf8");
      for (const m of text.matchAll(IMPORT)) {
        for (const name of m[1].split(",").map((s) => s.trim().split(/\s+as\s+/)[0]).filter(Boolean)) {
          if (BANNED.test(name)) found.push(`${relative(SRC, path)}: ${name}`);
        }
      }
    }
    expect(found).toEqual([]);
  });
});
