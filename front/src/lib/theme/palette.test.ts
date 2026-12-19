import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { parseThemePalette, parseThemeShape, themePaletteJson } from "../../../scripts/lib/themePalette.mjs";
import { describeCrossStack, REPO_ROOT } from "@/test/support/backend";

/**
 * globals.css is the one place a palette colour is set. Code that cannot read
 * CSS takes a generated copy; these fail while a copy is stale.
 */
const FRONT = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
const css = readFileSync(resolve(FRONT, "src/app/globals.css"), "utf8");
const REGENERATE = "globals.css changed: run `node scripts/gen-theme-palette.mjs` in front/ and commit";

describe("theme palette", () => {
  it("reads the accent and its family out of globals.css", () => {
    const { light, dark } = parseThemePalette(css);
    expect(light.spot).toMatch(/^#[0-9a-f]{6}$/);
    // The tokens that ARE the accent name it, never repeat its value.
    for (const token of ["accent", "ring", "chart-1", "sidebar-primary", "sidebar-ring"]) {
      expect(dark[token], `dark ${token}`).toBe(dark.spot);
    }
    for (const token of ["accent", "chart-1", "sidebar-primary"]) {
      expect(light[token], token).toBe(light.spot);
    }
    // Focus rings must show on cream, so the light ones take the text shade.
    for (const token of ["ring", "sidebar-ring"]) {
      expect(light[token], token).toBe(light["spot-text"]);
    }
    expect(dark["spot-text"]).toBe(dark.spot);
    expect(light["spot-warm"]).toMatch(/^#[0-9a-f]{6}$/);
  });

  it("reads the shape tokens the MCP cards mirror out of :root", () => {
    const shape = parseThemeShape(css);
    expect(Object.keys(shape)).toEqual(["weight-display", "radius"]);
    expect(shape["weight-display"]).toMatch(/^\d{3}$/);
    expect(shape.radius).toMatch(/^\S+$/);
    expect(JSON.parse(themePaletteJson(css)).shape).toEqual(shape);
  });

  it("front/src/lib/theme/palette.json is generated from it", () => {
    const file = readFileSync(resolve(FRONT, "src/lib/theme/palette.json"), "utf8");
    expect(file, `front/src/lib/theme/palette.json is stale — ${REGENERATE}`).toBe(themePaletteJson(css));
  });
});

describeCrossStack("theme palette ↔ back", () => {
  it("back/app/theme_palette.json is generated from it", () => {
    const file = readFileSync(resolve(REPO_ROOT, "back/app/theme_palette.json"), "utf8");
    expect(file, `back/app/theme_palette.json is stale — ${REGENERATE}`).toBe(themePaletteJson(css));
  });
});
