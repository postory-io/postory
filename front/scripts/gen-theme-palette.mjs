#!/usr/bin/env node
/**
 * Rewrite the generated palette copies from src/app/globals.css:
 *   front/src/lib/theme/palette.json  — the front's server code (theme-color meta)
 *   back/app/theme_palette.json       — letters, MCP cards, share cards, pages
 * Run from front/ after changing a colour in globals.css:
 *   node scripts/gen-theme-palette.mjs
 */
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { themePaletteJson } from "./lib/themePalette.mjs";

const FRONT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const text = themePaletteJson(readFileSync(resolve(FRONT, "src/app/globals.css"), "utf8"));

const targets = [resolve(FRONT, "src/lib/theme/palette.json")];
const back = resolve(FRONT, "../back/app");
if (existsSync(back)) targets.push(resolve(back, "theme_palette.json"));
else console.warn(`back/ not found at ${back}: only the front copy was written`);

for (const target of targets) {
  writeFileSync(target, text);
  console.log(`wrote ${target}`);
}
