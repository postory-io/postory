/**
 * A client's brand logo, as a bare glyph or as a small coloured tile.
 *
 * Server-safe (no hooks). Gemini's mark is painted with its own gradient: the
 * `<linearGradient>` sits in a zero-size sibling SVG and is addressed by id, so
 * every caller passes a `scope` that is unique on the page — two marks sharing
 * an id would both resolve to whichever comes first in the document, which
 * breaks when that one is inside a closed `<details>`.
 *
 * A parent that wants the saturated state (the hero row) sets
 * `--mark-active-fill: currentColor` on hover; the gradient is the fallback.
 */
import type { CSSProperties } from "react";

import { cn } from "@/lib/utils";

import { BRANDS, GEMINI_GRADIENT_FILL, GEMINI_STOPS, type BrandKey } from "./aiClientBrands";

/**
 * A tile's surface for one state. A framed brand (Gemini CLI) paints its fill
 * on the padding box and its gradient ring on the border box of one
 * background, behind a transparent border of `frameWidth` — so the ring keeps
 * the tile's radius and needs no wrapper element.
 */
export function tileBackground(brand: BrandKey, state: "rest" | "active"): string {
  const { frame } = BRANDS[brand];
  const fill = BRANDS[brand][state].bg;
  if (!frame) return fill;
  return `linear-gradient(${fill}, ${fill}) padding-box, ${frame} border-box`;
}

export function frameStyle(brand: BrandKey, frameWidth: string): CSSProperties | undefined {
  if (!BRANDS[brand].frame) return undefined;
  return { borderStyle: "solid", borderWidth: frameWidth, borderColor: "transparent" };
}

/** Gemini CLI's ">" — heavy, flat-ended, blue with a lavender point. */
function ChevronGlyph({ id, className }: { id: string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" className={className}>
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="#4285F4" />
          <stop offset="62%" stopColor="#4285F4" />
          <stop offset="100%" stopColor="#A78BE6" />
        </linearGradient>
      </defs>
      <polygon points="5,3.5 11,3.5 19.5,12 11,20.5 5,20.5 13.5,12" fill={`url(#${id})`} />
    </svg>
  );
}

/**
 * Grok Bot's face: a shaded white sphere cropped by the tile, peeking in from
 * the bottom-right, with two chunky tilted capsule eyes so it reads at 12px.
 * Fills its whole tile; the wrapper clips it to the tile's radius.
 */
function GrokBotGlyph({ id }: { id: string }) {
  return (
    <span aria-hidden="true" className="absolute inset-0 overflow-hidden rounded-[inherit]">
      <svg viewBox="0 0 24 24" focusable="false" className="block size-full">
        <defs>
          <radialGradient id={id} cx="0.4" cy="0.38" r="0.62">
            <stop offset="0%" stopColor="#FFFFFF" />
            <stop offset="55%" stopColor="#F2F2F2" />
            <stop offset="100%" stopColor="#C8C8C8" />
          </radialGradient>
        </defs>
        <rect width="24" height="24" fill="#1A1A1A" />
        <circle cx="14.9" cy="16.3" r="13.9" fill={`url(#${id})`} />
        <rect x="-1.8" y="-3" width="3.6" height="6" rx="1.8" fill="#111" transform="translate(9.6 14.6) rotate(-30)" />
        <rect x="-1.8" y="-3" width="3.6" height="6" rx="1.8" fill="#111" transform="translate(15.6 11.4) rotate(-30)" />
      </svg>
    </span>
  );
}

/** Muse's squiggle: the path and gradient of muse.ai's own favicon. */
function MuseGlyph({ id, className }: { id: string; className?: string }) {
  return (
    <svg viewBox="0 0 100 100" aria-hidden="true" focusable="false" className={className}>
      <defs>
        <linearGradient id={id} x1="133.245" y1="109.046" x2="24.9203" y2="-12.5565" gradientUnits="userSpaceOnUse">
          <stop offset="0.254808" stopColor="#0082FB" />
          <stop offset="0.697115" stopColor="#0064E0" />
          <stop offset="1" stopColor="#0040DC" />
        </linearGradient>
      </defs>
      <path
        d="M24.6257 16.1214C28.2365 16.1214 30.8187 18.9408 30.8187 23.3643C30.8185 27.7868 30.1055 31.7765 28.9225 40.2466C28.0743 46.1813 26.62 55.2418 26.0132 59.0088C27.1782 56.7815 29.9074 51.5757 30.3914 50.5982C36.1081 39.061 42.0657 28.7544 43.7826 26.0254C46.0594 22.382 48.062 20.9229 51.1597 20.9229C52.7685 20.923 54.6826 21.7357 55.6315 22.819C56.9178 24.2895 57.1859 26.6602 57.1411 29.244C57.0738 33.2073 56.5599 39.5264 55.8553 46.5698C55.5416 49.7057 54.9365 56.1066 54.5288 60.4004C58.1883 53.8532 64.9609 41.8109 67.6921 37.6058C70.0727 33.9402 72.466 31.5797 75.6836 31.5796C78.4595 31.5796 81.8809 33.5416 81.6772 38.7573C81.3774 46.4556 80.2673 63.2232 79.7607 70.7479C83.1662 65.7913 87.6377 58.4543 89.3148 55.6966C91.0104 52.908 92.75 50.6542 95.3898 50.5778C98.0987 50.4995 99.913 52.341 99.9959 55.1839C100.078 58.0277 98.3835 61.2256 96.1344 64.856C93.6937 68.7957 90.9621 73.0123 87.6383 76.9491C84.3148 80.8856 81.2604 83.8782 76.5991 83.8786C72.4243 83.8786 69.4869 81.1043 69.283 76.0254C69.1768 73.364 69.6804 67.6405 70.0602 63.1673C70.5 57.9875 71.0315 52.9861 71.403 49.6786C67.7337 56.3979 60.0101 70.4676 56.5348 75.9603C53.1343 81.3339 51.4774 83.2269 47.8882 83.2275C44.2977 83.2275 42.7226 80.6416 42.6717 76.7497C42.6142 72.5285 45.7852 47.1821 46.8587 38.737C45.1183 42.4616 40.839 51.6056 38.1551 57.0435C35.5587 62.3055 31.204 71.3978 28.0436 76.6357C25.7668 80.4094 23.2092 83.2273 19.4173 83.2275C15.6252 83.2275 13.4847 80.6784 13.4847 76.5788C13.4847 72.4794 14.6716 65.6492 15.9465 57.1777C16.5839 53.0781 17.3108 48.6133 18.1315 43.8761C18.7324 40.448 19.7764 34.4169 20.4183 30.7129C17.502 35.2539 12.2536 43.4278 10.6567 45.8903C8.88113 48.6291 7.28747 50.626 4.64681 50.6266C1.7329 50.6266 0.000532901 48.3522 0 45.7113C0 43.0703 1.34323 41.0344 3.52376 37.4512C6.32403 32.8465 11.3578 26.57 14.1154 23.2747C17.3656 19.3912 20.6139 16.1219 24.6257 16.1214Z"
        fill={`url(#${id})`}
      />
    </svg>
  );
}

export function BrandGlyph({
  brand,
  scope,
  className,
}: {
  brand: BrandKey;
  /** Unique per rendered mark on the page — namespaces the gradient id. */
  scope: string;
  className?: string;
}) {
  const { Icon, glyph, monogram, rest } = BRANDS[brand];
  const gradient = rest.fg === GEMINI_GRADIENT_FILL;
  const gradientId = `mcp-gemini-${scope}`;

  if (glyph === "grokBot") {
    return <GrokBotGlyph id={`mcp-grokbot-${scope}`} />;
  }

  if (glyph === "muse") {
    return <MuseGlyph id={`mcp-muse-${scope}`} className={className} />;
  }

  if (glyph === "chevron") {
    return <ChevronGlyph id={`mcp-chevron-${scope}`} className={className} />;
  }

  if (!Icon) {
    return (
      <span
        aria-hidden="true"
        className={cn(
          "flex items-center justify-center font-mono text-[0.62em] font-semibold leading-none tracking-tight",
          className,
        )}
      >
        {monogram}
      </span>
    );
  }

  return (
    <>
      {gradient && (
        <svg aria-hidden="true" width="0" height="0" className="absolute">
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="1" y2="1">
              {GEMINI_STOPS.map((stop, index) => (
                <stop
                  key={stop}
                  offset={`${(index / (GEMINI_STOPS.length - 1)) * 100}%`}
                  stopColor={stop}
                />
              ))}
            </linearGradient>
          </defs>
        </svg>
      )}
      <Icon
        aria-hidden="true"
        focusable="false"
        className={className}
        style={
          gradient
            ? { fill: `var(--mark-active-fill, url(#${gradientId}))` }
            : undefined
        }
      />
    </>
  );
}

/** Static tile for the guide: the logo in brand colour on its brand ground. */
export function BrandMark({
  brand,
  scope,
  className,
  glyphClassName,
  frameWidth = "2px",
}: {
  brand: BrandKey;
  scope: string;
  className?: string;
  glyphClassName?: string;
  /** Ring thickness for a framed brand; scale it with the tile. */
  frameWidth?: string;
}) {
  const { rest, frame } = BRANDS[brand];
  return (
    <span
      aria-hidden="true"
      className={cn(
        "relative inline-flex size-6 shrink-0 items-center justify-center rounded-lg",
        // Dark grounds (Claude Code, Grok, Codex) vanish on the dark theme
        // without a lighter ring.
        !frame && "ring-1 ring-foreground/10 dark:ring-white/20",
        className,
      )}
      style={{
        ...frameStyle(brand, frameWidth),
        background: tileBackground(brand, "rest"),
        color: rest.fg === GEMINI_GRADIENT_FILL ? undefined : rest.fg,
      }}
    >
      <BrandGlyph brand={brand} scope={scope} className={cn("size-3.5 text-[9px]", glyphClassName)} />
    </span>
  );
}
