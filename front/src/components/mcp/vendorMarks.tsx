/**
 * Official marks of AI clients react-icons does not carry, as `IconType`s: for
 * `aiClientBrands` (the menus, guide cards and tiles) and a page's `BrandTheme.mark`.
 * Drawn whole, in the vendor's own colours. Leaf module: no imports but types.
 *
 * Each is the vendor's file, whole, from `public/brands/`, drawn as an svg `<image>`: its
 * own document, so no gradient id clashes with another copy on the page and no page CSS
 * recolours it (an inline OpenClaw svg lost its body to both).
 * - OpenClaw: the lobster of its app favicon (`openclaw/openclaw`, `ui/public/favicon.svg`,
 *   read 2026-12-15), without its SMIL motion: the shapes and colours unchanged.
 * - Kimi: `kimi.com/pwa-512.png`, scaled to 256 px (every page's menu loads it: 18 KB, was 99 KB);
 *   Hermes Agent: `NousResearch/hermes-agent`, `apps/bootstrap-installer/src-tauri/icons/128x128@2x.png`, read 2026-12-15.
 */
import type { IconBaseProps } from "react-icons";

/** A vendor's image file in an svg box, so every place that sizes `svg` marks sizes it too. */
function rasterMark(src: string, inset: number) {
  return function RasterMark({ className }: IconBaseProps) {
    return (
      <svg viewBox="0 0 100 100" className={className} width="1em" height="1em" aria-hidden="true" focusable="false">
        <image href={src} x={inset} y={inset} width={100 - inset * 2} height={100 - inset * 2} preserveAspectRatio="xMidYMid meet" />
      </svg>
    );
  };
}

/** OpenClaw's lobster, whole. */
export const OpenClawMark = rasterMark("/brands/openclaw.svg", 0);
/** Kimi's app icon (the K and its blue dot on black), whole. */
export const KimiMark = rasterMark("/brands/kimi.png", 0);
/** Hermes Agent's app icon (Nous Research), whole. */
export const HermesAgentMark = rasterMark("/brands/hermes-agent.png", 0);
