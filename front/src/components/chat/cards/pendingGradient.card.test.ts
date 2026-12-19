/**
 * The card an AI app (Claude, ChatGPT) shows while an image or video is made wears this chat's own gradient
 * ("…"). A card carries its own copy of the CSS, so the
 * two are held together here: change one, change the other.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "vitest";

const WIDGETS = join(__dirname, "../../../../../back/app/mcp/widgets");
const css = readFileSync(join(__dirname, "pendingGradient.css"), "utf8");
const card = readFileSync(join(WIDGETS, "templates/generation.html"), "utf8");
const build = readFileSync(join(WIDGETS, "build.py"), "utf8");

const drifts = (text: string) =>
  [...text.matchAll(/translate\([^)]*\) scale\([^)]*\)/g)].map((m) => m[0].replace(/(?<!\d)0\./g, "."));

test("the AI-app card's making frame has the chat gradient's colours and drift", () => {
  for (const name of ["pg-base", "pg-3", "pg-4"]) {
    const value = new RegExp(`--${name}: ([^;]+);`).exec(css)?.[1];
    expect(value, name).toBeTruthy();
    expect(build).toContain(`"${name}": "${value}"`);
  }
  expect(drifts(css)).toHaveLength(12);
  expect(drifts(card)).toEqual(drifts(css));
});
