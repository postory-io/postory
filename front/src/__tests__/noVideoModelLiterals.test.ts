/**
 * The front never knows a video model (the model cut). Every id, tool key, label, limit and
 * role comes from `GET /api/videos/models` — a model added, cut or retired is a backend card, never a front edit.
 * This scans the app's own source for a model id or a tool key written into it.
 *
 * Left out, each with its reason: tests (fixtures name real ids), the generated API types and docs
 * (`types/api.generated.ts`, `content/api/*`), and the API docs' request examples (`app/[lang]/docs/api/apiExamples.ts`),
 * which must show a real model id a reader can send.
 */
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), "..");

const SKIP = [/^types\/api\.generated\.ts$/, /^content\/api\//, /^app\/\[lang\]\/docs\/api\/apiExamples\.ts$/];

/** A model id (or its provider prefix), or a tool key written as a string literal. */
const PATTERNS: [string, RegExp][] = [
  ["a Seedance model id", /bytedance\/seedance/],
  ["a Grok video model id", /x-ai\/grok-imagine-video/],
  ["a Veo model id", /google\/veo/],
  ["a HappyWan model id", /alibaba\/happywan/],
  ["the Grok subscription model id", /grok-subscription-video/],
  ["a fal model path", /fal-ai\//],
  ["an upscaler key", /["'`]bytedance_(standard|pro)["'`]/],
  ["a changer key", /["'`]kling["'`]/],
];

function sources(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules" || entry.name === "__tests__" || entry.name === "test") continue;
      sources(path, out);
    } else if (/\.tsx?$/.test(entry.name) && !/\.(test|spec)\.tsx?$/.test(entry.name)) {
      out.push(path);
    }
  }
  return out;
}

describe("no video model literals in the front", () => {
  it("names no model id or tool key outside the catalogue", () => {
    const found: string[] = [];
    for (const file of sources(SRC)) {
      const rel = relative(SRC, file).split("\\").join("/");
      if (SKIP.some((re) => re.test(rel))) continue;
      readFileSync(file, "utf8").split("\n").forEach((line, i) => {
        for (const [what, re] of PATTERNS) {
          if (re.test(line)) found.push(`${rel}:${i + 1} ${what}: ${line.trim().slice(0, 120)}`);
        }
      });
    }
    expect(found, "read it from GET /api/videos/models instead").toEqual([]);
  });
});
