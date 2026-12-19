/** UI-owned visual recipes. One palette, no per-tool colour:
 * the tools (Profile Audit) read the same look — a neutral tile, the lime button.
 *
 * The look (app/globals.css tokens, landing/frame/frame.css on public pages):
 * soft corners, white cards with a 1px soft border and a gentle shadow,
 * sentence-case labels, the lime accent for the main action. */

/** The neutral icon tile: page-header and section tiles. */
export const NEUTRAL_TILE_CLASS = "rounded-lg border border-line2 bg-panel text-foreground";

/** The lime accent button: Button's `accent` variant. */
export const ACCENT_BUTTON_CLASS =
  "bg-accent text-accent-foreground rounded-lg shadow-xs hover:bg-brand active:bg-brand/90";

/** Accent to its far end (--spot, --spot-warm); the middle stop is their even
 * mix, so the whole gradient follows the theme. */
export const UPGRADE_GRADIENT =
  "bg-gradient-to-r from-spot via-[color-mix(in_srgb,var(--spot)_50%,var(--spot-warm))] to-spot-warm";

export const UPGRADE_BUTTON_CLASS =
  `${UPGRADE_GRADIENT} text-accent-foreground rounded-lg shadow-xs hover:brightness-[1.06] active:brightness-95 focus-visible:ring-spot-text/40`;

/** A small sentence-case label: section heads, table heads, figure captions. */
export const CHASSIS_LABEL_CLASS =
  "text-xs font-medium leading-none text-faint";

/** The soft shadow a floating layer (dialog, menu, popover) casts. */
export const CHASSIS_EDGE_SHADOW = "shadow-float";

/** A dialog or sheet title: the display face at app density. */
export const CHASSIS_TITLE_CLASS =
  "font-display font-title tracking-[-0.015em] text-foreground";
