import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, extname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

/**
 * --spot is a light lime: a fill (black text on it) that vanishes on cream at
 * 1.2:1. Anything that must be SEEN in the accent — text, an icon, a border, a
 * ring, an outline, a chart line — takes --spot-text instead (deep lime on
 * cream, the lime itself on dark), "…".
 *
 * Fix a hit: `text-spot-text`, `border-spot-text`, `ring-spot-text`,
 * `var(--spot-text)`. A border or ring that frames a solid accent fill on the
 * same line (TSX) or in the same CSS block keeps the fill's colour.
 *
 * ON_DARK: a mark that always sits on a fixed dark surface (the same in both
 * themes, e.g. a black/60 chip over an image) keeps the bright lime — the deep
 * --spot-text would vanish there. Each entry is a file and a fragment of its
 * line (TSX) or of its rule's selector (CSS), with the reason.
 */
const ON_DARK: { file: string; line: string; reason: string }[] = [
  { file: "components/media/MediaTileChip.tsx", line: "<RiImageAiLine", reason: "always on a dark overlay chip (bg-black/60 over the image)" },
  { file: "components/media/MediaTileChip.tsx", line: "<RiVideoAiLine", reason: "as the AI image mark, on the same dark chip" },
  { file: "components/media/UpscalePendingTile.tsx", line: "bg-black text-white ring-1 ring-spot/60", reason: "the frame of a black tile (a video being made)" },
  { file: "components/media/UpscalePendingTile.tsx", line: "<Brush className=\"size-3.5 text-spot\"", reason: "on the tile's bg-black/55 chip" },
  { file: "components/media/UpscalePendingTile.tsx", line: "<RiHdLine className=\"size-3.5 text-spot\"", reason: "on the tile's bg-black/55 chip" },
  { file: "components/ui/video-play-button.tsx", line: "bg-black/55 text-spot", reason: "lime icon on the dark disc over a video" },
  { file: "app/[lang]/share/[token]/SharedChatMedia.tsx", line: "bg-black/55 text-spot", reason: "the same play mark on a shared chat's video tile" },
  { file: "components/landing/showcase/showcase.css", line: ".sc-pause:focus-visible > span", reason: "focus ring of the dark pause chip over a video" },
  { file: "components/features/video-hero/video-hero.css", line: ".vh-page .site-header :focus-visible", reason: "focus ring of the header over the film; the light menu panel's rows keep their own --spot-text ring (site-chrome.css)" },
  { file: "components/features/video-hero/video-hero.css", line: ".pf-hero.vh-hero h1 em", reason: "the headline on the darkened film, the ground in both themes" },
  { file: "components/features/video-hero/video-hero.css", line: ".vh-link:hover", reason: "a link on the same film" },
  { file: "components/features/video-hero/video-hero.css", line: '.vh-picks button[aria-pressed="true"]', reason: "the chosen film's frame on the same film" },
  { file: "components/start/band/band.css", line: ".ta-arrow", reason: "on the Try card's dark art (the blurred, darkened photo)" },
  { file: "components/start/band/band.css", line: ".ta-cmp-handle:focus-visible i", reason: "focus ring of the before/after handle over the photo, the same in both themes" },
];
const onDark = (rel: string, line: string) => ON_DARK.some((e) => rel === e.file && line.includes(e.line));
const SRC = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const END = String.raw`(?![-\w])`;
const SOLID_TW = /(?<![-\w:])(?:[\w-]+:)*bg-(?:spot|accent)(?![-\w/])/;
const TW_TEXT = new RegExp(String.raw`\b(?:text-(?:spot|accent|brand)|accent-accent|(?:fill|stroke|decoration|caret)-(?:spot|accent)(?!/))${END}`, "g");
const TW_LINE = new RegExp(String.raw`\b(?:border|border-[lrtbxy]|ring|outline|divide-[xy]|divide)-(?:spot|accent)${END}`, "g");
const CSS_PROP =
  /(?<![-\w])(color|stroke|fill|border(?:-[a-z]+)*|outline(?:-color)?|text-decoration-color|caret-color|accent-color|box-shadow)\s*:[^;{}]*?var\(--(?:spot|accent|brand)\)/g;
const CSS_SOLID = /background(?:-color)?\s*:\s*var\(--(?:spot|accent|brand)\)/;
const LINE_PROPS = /^(border|outline|box-shadow)/;

function* files(dir: string): Generator<string> {
  for (const name of readdirSync(dir)) {
    const path = resolve(dir, name);
    if (statSync(path).isDirectory()) yield* files(path);
    else if ([".tsx", ".ts", ".css"].includes(extname(name)) && !name.includes(".test.")) yield path;
  }
}

describe("accent roles", () => {
  it("never paints text, icons or lines in the fill lime", () => {
    const hits: string[] = [];
    for (const path of files(SRC)) {
      const rel = relative(SRC, path);
      const text = readFileSync(path, "utf8");
      if (path.endsWith(".css")) {
        for (const [, selector, block] of text.matchAll(/([^{}]*)(\{[^{}]*\})/g)) {
          if (onDark(rel, selector)) continue;
          const solid = CSS_SOLID.test(block);
          for (const m of block.matchAll(CSS_PROP)) {
            if (solid && LINE_PROPS.test(m[1])) continue;
            hits.push(`${rel}: ${m[0].trim()}`);
          }
        }
        // `@apply` takes Tailwind classes: the same rules as TSX.
        text.split("\n").forEach((line, i) => {
          if (!/@apply\b/.test(line)) return;
          for (const m of line.matchAll(TW_TEXT)) hits.push(`${rel}:${i + 1}: ${m[0]}`);
          if (!SOLID_TW.test(line)) for (const m of line.matchAll(TW_LINE)) hits.push(`${rel}:${i + 1}: ${m[0]}`);
        });
        continue;
      }
      text.split("\n").forEach((line, i) => {
        if (onDark(rel, line)) return;
        for (const m of line.matchAll(TW_TEXT)) hits.push(`${rel}:${i + 1}: ${m[0]}`);
        if (!SOLID_TW.test(line)) for (const m of line.matchAll(TW_LINE)) hits.push(`${rel}:${i + 1}: ${m[0]}`);
      });
    }
    expect(hits, "accent as text/line must be --spot-text").toEqual([]);
  });
});
