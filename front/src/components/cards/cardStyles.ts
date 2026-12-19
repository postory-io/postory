/**
 * The app cards' visual vocabulary, in one place — every Home, Analytics and
 * onboarding card takes its frame, rows, tiles, pills and type from here, so nothing is re-typed per card.
 * It speaks the look (app/globals.css tokens; landing/frame/frame.css on
 * the public pages) at app density: rounded white panels (`border-line2`,
 * a soft shadow), wells in `--panel`, small sentence-case labels for titles,
 * eyebrows and links, figures in the display face.
 *
 * Clay is rationed: the today cell, progress, the sparkline, the Reminder
 * pill and the one primary action. Status
 * colours (--run / --wait / --block) live only on dots, tiles and pills.
 */

export const HOME_CARD = "rounded-2xl border border-line2 bg-card shadow-card";

/** A card that is one link: a gentle lift and a lime rule on hover. */
export const LIFT = "transition-[transform,box-shadow,border-color] duration-200 hover:-translate-y-0.5 hover:border-spot-text/60 hover:shadow-float motion-reduce:hover:translate-y-0";
/** A card-coloured panel inside a hero or well, ruled by the line colour. */
export const PANEL = "rounded-xl border border-line2 bg-card";

export const CARD_HEADER = "flex items-center justify-between gap-3 px-5 pt-4";
export const CARD_TITLE = "text-xs font-medium text-dim";

export const WELL = "bg-panel";
export const HOVER_WELL = "transition-colors hover:bg-spot-text/[0.05]";
export const HAIRLINE = "border-line";
/** A hairline across the top of a strip — footers, split rows. */
export const HAIR_T = "border-t border-line";
/** The divider colour between cells, stronger than a hairline (the chassis rule). */
export const LINE = "border-line2";
/** The same rule on the left side only — a column divider in a cell that
 *  also carries a row hairline (`HAIR_T`), so the two colours never mix. */
export const LINE_L = "border-l-line2";
export const HAIRLINES = "divide-y divide-line";
export const FAINT = "text-faint";
export const FOCUS =
  "outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-card";

/** A row inside a `px-2` list: the hover wash sits inset from the card edge. */
export const ROW = "flex min-w-0 items-center gap-3 rounded-xl px-3 py-2.5";
export const ROW_LINK = `${ROW} ${HOVER_WELL} ${FOCUS}`;
export const ROW_TITLE = "truncate text-[13.5px] font-medium text-foreground";
export const ROW_META = "truncate text-[12.5px] text-muted-foreground";

/** Status text on a 10% status wash: the status colour pulled toward ink so small text reads. */
const RUN_INK = "text-[color-mix(in_srgb,var(--run)_78%,var(--ink))]";
const WAIT_INK = "text-[color-mix(in_srgb,var(--wait)_70%,var(--ink))]";
const BLOCK_INK = "text-[color-mix(in_srgb,var(--block)_82%,var(--ink))]";

export const TILE =
  "grid size-8 shrink-0 place-items-center rounded-[10px] text-foreground-secondary [&_svg]:size-4 [&_svg]:stroke-[1.75]";
export const TILE_NEUTRAL = `${TILE} ${WELL}`;
export const TILE_BROKEN = `${TILE} bg-block/10 ${BLOCK_INK}`;
export const TILE_WAITING = `${TILE} bg-wait/10 ${WAIT_INK}`;
export const TILE_GOOD = `${TILE} bg-run/10 ${RUN_INK}`;
/** A run in flight — the one tile clay tints, beside the clay progress bar. */
export const TILE_CLAY = `${TILE} bg-spot/[0.12] text-spot-text`;

export const PILL =
  "inline-flex h-5 shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2 text-[11px] font-medium [&_svg]:size-3";
export const PILL_NEUTRAL = `${PILL} ${WELL} text-dim`;
export const PILL_COUNT = `${PILL} ${WELL} tabular-nums text-foreground-secondary`;
export const PILL_BROKEN = `${PILL} bg-block/10 ${BLOCK_INK}`;
export const PILL_WAITING = `${PILL} bg-wait/10 ${WAIT_INK}`;
export const PILL_CLAY = `${PILL} bg-spot/[0.12] text-spot-text`;
export const PILL_GOOD = `${PILL} bg-run/10 ${RUN_INK}`;

export const DOT = "inline-block size-1.5 shrink-0 rounded-full";
export const DOT_TONE = {
  good: "bg-run",
  waiting: "bg-wait",
  broken: "bg-block",
  neutral: "bg-faint2",
} as const;

/** The date line's type: small, sentence case. */
export const MONO_CAP = "text-xs";
/** The quiet "Beta" tag the sidebar uses. */
export const BETA =
  "inline-flex shrink-0 rounded-full border border-line2 px-1.5 text-[10.5px] leading-4 text-faint";
/** A 20px platform glyph chip, stacked with `-space-x-1`. */
export const GCHIP =
  "grid size-5 shrink-0 place-items-center rounded-full bg-card ring-1 ring-line2 [&_svg]:size-[11px]";

export const EYEBROW = "text-[11px] font-medium text-faint";
export const LINK =
  "inline-flex items-center gap-1 text-xs text-dim transition-colors hover:text-spot-text [&_svg]:size-3.5 " +
  FOCUS;

/** A figure in the display face. */
export const METRIC = "font-display text-[30px] font-extrabold leading-none tracking-[-0.025em] tabular-nums text-foreground";

const BTN =
  "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-3 text-xs font-medium transition-colors disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0 " +
  FOCUS;
export const BTN_INK = `${BTN} bg-primary text-primary-foreground hover:bg-spot hover:text-accent-foreground`;
/** The page's one primary action: clay, ink on hover (the public header's Start). */
export const BTN_CLAY = `${BTN} bg-spot text-accent-foreground hover:bg-primary hover:text-primary-foreground`;
export const BTN_GHOST = `${BTN} bg-card text-foreground inset-ring inset-ring-line2 hover:text-spot-text hover:inset-ring-spot-text`;
/** Size modifier for the small row button — 28px. */
export const BTN_SM = "h-7 px-2.5 text-[11px] [&_svg]:size-3.5";
/** Size modifier for the rare large button — 40px. */
export const BTN_LG = "h-10 px-4 text-[12px]";

/**
 * Pass the size class BEFORE this in `cn()`: tailwind-merge drops a `leading-*`
 * that precedes a `text-[size]`, and the H1 then inherits the body's 1.5.
 * The display face at the display weight (`--weight-display`), tight.
 */
export const H1_SERIF = "font-display font-title leading-[1.08] tracking-[-0.025em] text-foreground";

/**
 * "3 drafts waiting" → ["3", " drafts waiting"], so the figure can be set in
 * foreground while the words stay muted. Null when the translated text does
 * not open with a number — it then renders whole.
 */
export function splitLeadFigure(text: string): [string, string] | null {
  const match = /^(\d(?:[\d.,  ]*\d)?)(\D[\s\S]*)?$/.exec(text);
  return match ? [match[1], match[2] ?? ""] : null;
}

/** Home's page frame — full width in every state, gutters only. */
export const HOME_FRAME = "w-full px-4 pt-5 pb-10 md:px-6 md:pt-0 xl:px-8";

/** A skeleton bar at a real text height. */
export const SKELETON_BAR = "animate-pulse rounded-md bg-panel";
