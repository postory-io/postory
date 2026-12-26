/**
 * Which pages have the whole English catalogue, read from the source. The root layout carries only what a
 * public page draws (`locales/public/en.json`): an app page outside `<AppText>` would show raw ids.
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, it } from "vitest";

import { isPublicPath } from "@/lib/i18n/routes";

const FRONT = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
const PAGES = join(FRONT, "src/app/[lang]");
/** Theirs are in `public/en.json` too: scripts/i18n.mjs LIGHT_PAGES. */
const LIGHT = [...(readFileSync(join(FRONT, "scripts/i18n.mjs"), "utf8").match(/LIGHT_PAGES = \[(.*?)\]/)?.[1] ?? "").matchAll(/"([^"]+)"/g)].map((m) => m[1]);

const pages = readdirSync(PAGES, { recursive: true, encoding: "utf8" })
  .filter((file) => /(^|\/)page\.tsx$/.test(file))
  .map((file) => dirname(join(PAGES, file)));
const urlOf = (dir: string) => `/${relative(PAGES, dir).split("/").filter((part) => part && !/^\(.*\)$/.test(part)).join("/")}`;
const isLight = (dir: string) => LIGHT.includes(relative(PAGES, dir).replace(/^\(cloud\)\//, "").split("/")[0]);

/** The layouts a page stands in, below the root one. */
function layoutsOver(dir: string): string[] {
  const found = [];
  for (let at = dir; at !== PAGES; at = dirname(at)) if (existsSync(join(at, "layout.tsx"))) found.push(join(at, "layout.tsx"));
  return found;
}
const hasAppText = (dir: string) => layoutsOver(dir).some((layout) => readFileSync(layout, "utf8").includes("<AppText>"));

it("every page of the app stands in <AppText>", () => {
  const app = pages.filter((dir) => !isPublicPath(urlOf(dir)) && !isLight(dir));
  expect(app.length).toBeGreaterThan(20);
  expect(app.filter((dir) => !hasAppText(dir)).map(urlOf)).toEqual([]);
});

it("no public or sign-in page does: it would download the app's text", () => {
  expect(pages.filter((dir) => (isPublicPath(urlOf(dir)) || isLight(dir)) && hasAppText(dir)).map(urlOf)).toEqual([]);
});
