/**
 * The root stylesheet's Tailwind sources (
 * scripts/tailwind-public-sources.mjs): globals.css carries the utilities of
 * the core routes' import graph, app-utilities.css every utility. A route or
 * module that imports the full sheet leaves the core; what stays must be every
 * file a public page renders.
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";

import postcss from "postcss";
import { describe, expect, it } from "vitest";

import tailwindPublicSources, {
  FULL_SHEET,
  publicSourceFiles,
  routeEntries,
} from "../../../scripts/tailwind-public-sources.mjs";

const FRONT = join(__dirname, "..", "..", "..");
const rel = (file: string) => relative(FRONT, file);
const core = publicSourceFiles(FRONT).map(rel);
const entries = new Map(routeEntries(FRONT).map((e) => [rel(e.file), e.full]));

describe("the core: files the public routes import", () => {
  it.each([
    "src/app/[lang]/layout.tsx",
    "src/components/providers/lazyRootDialogs.tsx",
    // The failed-publishes button, mounted on any page once a publish failed.
    "src/components/post/publishing/PublishingDialogs.tsx",
  ])("includes %s", (file) => {
    expect(core).toContain(file);
  });

  it("follows no route that loads the full sheet", () => {
    for (const prefix of ["src/app/[lang]/(protected)/", "src/app/[lang]/(cloud)/admin/", "src/app/[lang]/settings/", "src/app/[lang]/share/", "src/app/[lang]/(cloud)/welcome/"]) {
      expect(core.filter((file) => file.startsWith(prefix))).toEqual([]);
    }
  });

  it.each([
    ["src/components/providers/rootDialogs.tsx", "cloud/components/billing/BuyCreditsDialog.tsx"],
    ["src/components/providers/rootDialogs.tsx", "src/components/post/PublishFailuresDialog.tsx"],
  ])("stops at %s, which imports the full sheet: what it imports loads with it", (boundary, behind) => {
    expect(readFileSync(join(FRONT, boundary), "utf8")).toContain(FULL_SHEET);
    expect(core).not.toContain(boundary);
    expect(core).not.toContain(behind);
  });

  it("drops tests and stylesheets", () => {
    expect(core.filter((file) => /\.test\.|\.css$/.test(file))).toEqual([]);
  });
});

describe("route entries", () => {
  it.each([
    ["src/app/[lang]/(protected)/layout.tsx", true],
    ["src/app/[lang]/ai-apps/approve/page.tsx", true],
    // A shared chat renders the app's whole chat: 333 files it would add to every public page's sheet.
    ["src/app/[lang]/share/[token]/page.tsx", true],
  ])("%s loads the full sheet: %s", (file, full) => {
    expect(entries.get(file)).toBe(full);
  });
});

describe("the PostCSS plugin", () => {
  const globals = join(FRONT, "src/app/globals.css");
  const run = (production: boolean, from = globals) =>
    postcss([tailwindPublicSources({ production })]).process("a{}", { from }).css;


  it("scans the whole front in dev", () => {
    expect(run(false)).toBe('a{}\n@source "../.."');
  });

  it("leaves every other stylesheet alone", () => {
    expect(run(true, join(FRONT, "src/app/app-utilities.css"))).toBe("a{}");
  });
});

describe("the custom classes moved to the full sheet", () => {
  const sheet = readFileSync(join(FRONT, "src/app", FULL_SHEET), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const classes = [...new Set([...sheet.matchAll(/^\s*\.([a-z][\w-]*)\s*(?:\{|::)/gm)].map((m) => m[1]))];
  const coreCode = core.map((file) => readFileSync(join(FRONT, file), "utf8")).join("\n");

  it("are found", () => {
    expect(classes).toEqual(expect.arrayContaining(["heading-1", "shimmer-text", "animate-glow-focus"]));
  });

  it("are used by no core file — one a public page renders belongs in globals.css", () => {
    const used = classes.filter((name) => new RegExp(`(?<![\\w-])${name}(?![\\w-])`).test(coreCode));
    expect(used).toEqual([]);
  });
});

describe("theme variables", () => {
  // Tailwind writes a theme variable (an @theme entry such as --color-card) to
  // :root only from a sheet whose sources name it. app-utilities.css only
  // @references globals.css, so a theme variable named by app code alone, as in
  // `shadow-[0_0_0_2px_var(--color-card)]`, is defined nowhere: code names the
  // chassis variable (--card) instead.
  const globalsCss = readFileSync(join(FRONT, "src/app/globals.css"), "utf8");
  const themeVars = new Set(
    [...globalsCss.matchAll(/@theme[^{]*\{([\s\S]*?)\n\}/g)].flatMap((m) =>
      [...m[1].matchAll(/^\s*(--[\w-]+)\s*:/gm)].map((v) => v[1]),
    ),
  );
  const codeFiles = (dir: string): string[] =>
    readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const path = join(dir, entry.name);
      if (entry.isDirectory()) return codeFiles(path);
      return /\.(tsx?|jsx?)$/.test(entry.name) && !/\.(test|spec)\./.test(entry.name) ? [path] : [];
    });

  it("are found", () => {
    expect(themeVars).toContain("--color-card");
  });

});

describe("the self-hosted latin faces", () => {
  const layout = readFileSync(join(FRONT, "src/app/[lang]/layout.tsx"), "utf8");
  const fontsCss = readFileSync(join(FRONT, "src/app/fonts/fonts.css"), "utf8");
  const preloaded = [...layout.matchAll(/"(\/fonts\/[^"]+\.woff2)"/g)].map((m) => m[1]);
  const declared = [...fontsCss.matchAll(/url\("(\/fonts\/[^"]+)"\)/g)].map((m) => m[1]);

  it("preloads exactly the faces fonts.css serves from public/fonts", () => {
    expect(preloaded).toHaveLength(4);
    expect([...preloaded].sort()).toEqual([...declared].sort());
  });

  it.each(["inter-latin", "manrope-latin", "geist-mono-latin", "playfair-display-latin"])(
    "%s exists under its content hash",
    (face) => {
      const href = preloaded.find((p) => p.startsWith(`/fonts/${face}.`));
      expect(href).toMatch(/^\/fonts\/[a-z-]+\.[0-9a-f]{8}\.woff2$/);
      expect(existsSync(join(FRONT, "public", href!))).toBe(true);
    },
  );
});
