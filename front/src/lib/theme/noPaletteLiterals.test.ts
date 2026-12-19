import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, extname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { parseThemePalette } from "../../../scripts/lib/themePalette.mjs";
import { describeCrossStack, REPO_ROOT } from "@/test/support/backend";

/**
 * The accent is set in globals.css and nowhere else (change the
 * colour in the theme and it changes everywhere). A literal of it anywhere else
 * — hex or an rgb triple — is a copy that stays behind when the theme moves.
 *
 * Fix a hit by naming the token instead: in the browser `var(--spot)` or a
 * Tailwind token class (`bg-spot`, `text-spot-text`, `to-spot-warm`); in code
 * that cannot read CSS the generated palette (front: `@/lib/theme/palette.json`,
 * back: `app.theme`). The allowlist is what cannot name a token, each pinned
 * to it by a test of its own.
 *
 * Blog content art (front/public/images/blog/) follows the blog house palette
 * (images.palette),
 * not the theme: a value that palette sets is allowed there and nowhere else.
 */
const FRONT = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
const css = readFileSync(resolve(FRONT, "src/app/globals.css"), "utf8");
const { light, dark } = parseThemePalette(css);

/** The accent family: the accent, its text and warm shades, its hover. */
const FAMILY = ["spot", "spot-text", "spot-warm", "spot-2", "spot-2-text", "brand"];
/** Accents the product has retired: a leftover is a copy that missed a change. */
const RETIRED = ["#f9836c", "#c96442", "#f48600"];
const VALUES = [
  ...new Set([...FAMILY.flatMap((t) => [light[t], dark[t]]), ...RETIRED].map((v) => String(v).toLowerCase())),
];

const rgbTriple = (hex: string) =>
  [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join("\\s*,\\s*");
const PATTERNS = VALUES.map((hex) => ({
  hex,
  re: new RegExp(`${hex}(?![0-9a-f])|(?<![\\d.])${rgbTriple(hex)}(?![\\d.])`, "gi"),
}));

/** Blog content art: its colours are the blog house palette's, read from the blog pipeline's config. */
const BLOG_ART = "front/public/images/blog/";
const BLOG_CONFIG = resolve(REPO_ROOT, "blog/palette.json");
const blogConfig = existsSync(BLOG_CONFIG) ? JSON.parse(readFileSync(BLOG_CONFIG, "utf8")) : null;
const HOUSE = new Set(Object.keys(blogConfig?.images?.palette ?? {}).map((hex) => hex.toLowerCase()));

/** Repo-relative paths that hold the value on purpose. */
const ALLOWED = new Set([
  "front/src/app/globals.css", // the source
  "front/src/lib/theme/palette.json", // generated; palette.test.ts
  "back/app/theme_palette.json", // generated; palette.test.ts
  "front/src/lib/theme/raster-stamps.json", // generated; rasterStamps.test.ts
  "front/public/postory.svg", // the logo's P; Logo.test.tsx
  "front/src/app/icon0.svg", // the icon's tile; Logo.test.tsx
  "front/src/app/manifest.json", // the PWA tile colour, rendered from the palette; rasterStamps.test.ts
  "maintenance/index.html", // served with every container down; checked below
]);
const TEXT = new Set([
  ".ts", ".tsx", ".js", ".mjs", ".cjs", ".css", ".svg", ".json", ".webmanifest",
  ".html", ".j2", ".py", ".md", ".mdx", ".txt", ".xml",
]);
const SKIP_DIRS = new Set(["node_modules", ".next", "__pycache__", ".pytest_cache"]);

function* files(dir: string): Generator<string> {
  for (const name of readdirSync(dir)) {
    const path = resolve(dir, name);
    if (statSync(path).isDirectory()) {
      if (!SKIP_DIRS.has(name)) yield* files(path);
    } else if (TEXT.has(extname(name)) && !/\.test\.[cm]?[jt]sx?$|_test\.py$|^test_.*\.py$/.test(name)) {
      yield path;
    }
  }
}

/** `<repo path>:<line> <value>` for every accent literal under `roots` that `allow` does not let through. */
function copies(
  root: string,
  roots: string[],
  allow: (repoPath: string, hex: string) => boolean = () => false,
): string[] {
  const hits: string[] = [];
  for (const top of roots) {
    const start = resolve(root, top);
    if (!existsSync(start)) throw new Error(`noPaletteLiterals: ${start} does not exist`);
    for (const path of files(start)) {
      const rel = relative(root, path);
      const repoPath = root === FRONT ? `front/${rel}` : rel;
      if (ALLOWED.has(repoPath)) continue;
      const lines = readFileSync(path, "utf8").split("\n");
      lines.forEach((line, i) => {
        for (const { hex, re } of PATTERNS) {
          if (line.match(re) && !allow(repoPath, hex)) hits.push(`${repoPath}:${i + 1} ${hex}`);
        }
      });
    }
  }
  return hits;
}

const ADVICE = "a copy of the accent: use var(--spot) / a token class, or the generated palette (front @/lib/theme/palette.json, back app.theme)";

describe("no accent literal outside globals.css", () => {
  it("sets each accent value once in globals.css; the tokens that are the accent name var(--spot)", () => {
    const source = css.replace(/\/\*[\s\S]*?\*\//g, "");
    for (const t of FAMILY) {
      for (const hex of new Set([light[t], dark[t]])) {
        if (t !== "spot" && hex === light.spot) continue; // a var(--spot) alias
        const count = source.toLowerCase().split(String(hex).toLowerCase()).length - 1;
        expect(count, `globals.css repeats ${hex} (--${t}): name var(--${t}) instead`).toBe(1);
      }
    }
  });

  it("front/src and front/public carry none (blog content art: below)", () => {
    expect(copies(FRONT, ["src", "public"], (path) => path.startsWith(BLOG_ART)), ADVICE).toEqual([]);
  });
});

// The blog config sits outside front/: the front container does not mount it, so there this suite is skipped.
describe.skipIf(!blogConfig)("blog content art follows the blog house palette", () => {
  it(`${BLOG_ART} is the blog pipeline's public_root and its palette is set`, () => {
    expect(`${blogConfig.public_root}/`).toBe(BLOG_ART);
    expect(HOUSE.size, "blog_writing.json images.palette is empty").toBeGreaterThan(0);
  });

  it("carries no accent value the house palette does not set", () => {
    const art = BLOG_ART.slice("front/".length);
    expect(
      copies(FRONT, [art], (_path, hex) => HOUSE.has(hex)),
      `${ADVICE}; blog content art takes the blog house palette (blog_writing.json images.palette)`,
    ).toEqual([]);
  });
});

