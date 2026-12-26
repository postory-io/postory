/**
 * The composer's glass look: translucent, blurred surfaces with a hairline edge.
 * One place for the classes, the colours being
 * globals.css tokens (--glass, --glass-line, --glass-hover, --glass-chip,
 * --seg-*), light and dark.
 */

/** A popover or menu opened from the composer: translucent, blurred, a hairline and a soft lift. */
export const GLASS_POPOVER =
  "rounded-[12px] border border-glass-line bg-glass text-ink shadow-glass backdrop-blur-[32px] backdrop-saturate-150";

/** The composer's own box: the same glass, blurred harder, rounder. */
export const GLASS_BOX =
  "rounded-3xl border border-glass-line bg-glass shadow-glass backdrop-blur-[48px] backdrop-saturate-150";

const TOOL_BASE =
  "tap-target inline-flex h-9 shrink-0 cursor-pointer items-center rounded-[10px] border border-transparent bg-glass-chip text-sm text-dim transition-colors " +
  // Open by `aria-expanded`: a tooltip on the same button overwrites the popover's `data-state`.
  "hover:bg-glass-chip-hover hover:text-ink aria-expanded:bg-glass-chip-hover aria-expanded:text-ink " +
  "outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50";

/** A toolbar chip on the composer (a label and its chevron): 36px, filled, no border. A choice changes its words, never its colours. */
export const TOOL_PILL = `${TOOL_BASE} gap-1.5 pl-3 pr-2.5`;

/** An icon-only toolbar button: the same, square. */
export const TOOL_ICON = `${TOOL_BASE} size-9 justify-center`;

/** A row of a glass menu (attach, add to post): 40px, 14px, its icon in a small tile. */
export const GLASS_MENU_ITEM = "min-h-10 gap-3 rounded-lg px-2 py-1.5 text-sm text-ink";

/** The small rounded tile a glass menu row's icon sits in. */
export const GLASS_MENU_ICON =
  "flex size-8 shrink-0 items-center justify-center rounded-lg bg-glass-chip text-ink [&_svg]:size-4";
