import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { parseThemePalette } from "../../scripts/lib/themePalette.mjs";
import { Logo } from "./Logo";

const FRONT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const read = (path: string) => readFileSync(resolve(FRONT, path), "utf8");

describe("Logo", () => {
  it("draws the P as a 20×30 mask of the postory SVG in the theme's accent-text shade", () => {
    const { container } = render(<Logo />);

    // jsdom drops the `mask` shorthand, so read the style as written.
    const mark = container.querySelector('span[aria-hidden="true"][style*="postory.svg"]');
    expect(mark).not.toBeNull();
    expect(mark!.className).toContain("h-[30px]");
    expect(mark!.className).toContain("w-5");
    expect(mark!.className).toContain("bg-spot-text");
    // The name is text, whole (crawlers and Google's brand check read "Postory", not "ostory").
    expect(container.textContent).toBe("Postory");
    expect(screen.getByText("ostory")).toBeInTheDocument();
  });

  // The P is an <img>/favicon, so it cannot read the CSS token: its fill is
  // baked into the SVGs (and the raster icons made from them) and must be
  // changed with --spot-ink (the hero's Postory Agent tile: dark P on the lime).
  it("paints the P in the light theme's --spot-ink", () => {
    const spot = parseThemePalette(read("src/app/globals.css")).light["spot-ink"];
    expect(spot).toBeTruthy();
    for (const svg of ["public/postory.svg", "src/app/icon0.svg"]) {
      const fills = [...read(svg).matchAll(/<path[^>]*fill="(#[0-9a-f]{6})"/gi)].map((m) => m[1].toLowerCase());
      expect(fills, svg).toEqual([spot!.toLowerCase()]);
    }
  });
});
