import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * The open half of the front builds without the closed one: `@/x` finds `cloud/x` first and `src/x` after it
 * (tsconfig), so a file only the closed half has would be missed in the open edition alone. What an import
 * takes from a file both halves have is held by the type check of the exported copy.
 */
const FRONT = resolve(__dirname, "../../..");
const SRC = join(FRONT, "src");
const CLOUD = join(FRONT, "cloud");
const IMPORT = /(?:from\s+|import\s+|import\(\s*|require\(\s*)["']([^"']+)["']/g;
const ENDINGS = ["", ".ts", ".tsx", ".mjs", ".js", ".json", ".css", "/index.ts", "/index.tsx"];

/** Closed though it stands in src, where Next.js looks for it: open-core/manifest.json leaves it out. */
const CLOSED = join(SRC, "middleware.ts");

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === "(cloud)" ? [] : sources(path);
    return /\.tsx?$/.test(entry.name) && !/\.(?:test|spec)\.tsx?$/.test(entry.name) && path !== CLOSED ? [path] : [];
  });
}

describe("the open core", () => {
  it("imports only files it has", () => {
    const files = sources(SRC);
    expect(files.length).toBeGreaterThan(1000);
    const missing = files.flatMap((file) =>
      [...readFileSync(file, "utf8").matchAll(IMPORT)]
        .map(([, name]) => name)
        .filter((name) => name.startsWith("@/") || name.startsWith("."))
        .filter((name) => {
          const target = name.startsWith("@/") ? join(SRC, name.slice(2)) : resolve(dirname(file), name);
          return target.startsWith(CLOUD) || !ENDINGS.some((ending) => statSync(target + ending, { throwIfNoEntry: false })?.isFile());
        })
        .map((name) => `${relative(FRONT, file)}: ${name}`),
    );
    expect(missing).toEqual([]);
  });
});
