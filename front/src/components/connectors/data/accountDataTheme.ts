import { UPGRADE_GRADIENT } from "@/components/ui/visual-recipes";

/**
 * The Data drawer's tone: the app's own clay accent and warm CTA gradient.
 *
 * It ran on an invented indigo → violet → cyan palette until 2026-09-11, on the
 * theory that the three tools already owned teal, emerald and amber, so data
 * should take the one cool tone none of them used. We overruled it:
 * nothing else in the app is indigo, and the shadcn `Checkbox` keeps the clay
 * accent whatever the card around it does — so coral checkboxes sat inside
 * indigo-selected cards, which is the clash he saw. One vocabulary now: the
 * `accent` token (defined per theme in `globals.css`) for
 * selection, progress and live state, and the app-wide `UPGRADE_GRADIENT` for
 * the identity rail.
 *
 * Every colour the drawer wears is named here — `AccountDataHeader`,
 * `ImportChooseStep`, `ActiveRunCard`, `ConnectorDataLine`,
 * `ImportConfirmDialog` and the connector card all read
 * these constants, so the surface moves as one. A hard-coded colour at a call
 * site is the defect this file exists to prevent; there were three.
 *
 * The band is a soft tint, not a saturated fill. `ResponsiveModalContent`
 * renders the sheet's own close button at `top-3 right-3` in
 * `text-muted-foreground` and takes no prop to hide it — a saturated header
 * would have put that control at ~2:1 contrast on its own background. The rail
 * carries the identity; the band stays legible in both themes.
 */

/** The 3 px identity rail. Imported, never re-typed: one gradient, one home. */
export const DATA_RAIL = UPGRADE_GRADIENT;

/**
 * The header band behind the avatar and stat line — the house soft tint, the
 * same one `AuditCostPanel` and `ScanOrderSummary` wear. `via-card` is what
 * keeps it legible on cream (`#faf9f5`) and on charcoal (`#141413`) alike.
 */
export const DATA_BAND =
  "bg-gradient-to-br from-accent/10 via-card to-wait/5";

/** Text and icons that should read as "this surface". */
export const DATA_ACCENT_TEXT = "text-spot-text";

/** A filled chip on the accent, for the live-run dot and the progress bar. */
export const DATA_ACCENT_BG = "bg-accent";

/** A selected option card. */
export const DATA_SELECTED_CARD =
  "border-spot-text/40 bg-accent/[0.06] ring-1 ring-spot-text/20";

export const DATA_UNSELECTED_CARD =
  "border-border bg-card hover:border-spot-text/35 hover:bg-muted/40";

/**
 * The run in flight.
 *
 * Not `DATA_BAND`: the band's middle stop IS `--card`, which is the sheet's own
 * background, so a card wearing it would have read as a faint outline in the
 * middle of the Activity tab. A live run is the one thing on that tab that
 * should be impossible to miss, so it takes a flat accent tint instead.
 */
export const DATA_ACTIVE_CARD = "border-spot-text/30 bg-accent/[0.06]";

/**
 * A tile sitting ON the band: the header's two stat panels.
 *
 * `--muted` is the one token that lifts in BOTH themes — `#f0eee6` under a
 * white card, `#30302e` over a `#1e1e1c` one — which is why it is the drawer's
 * existing panel fill (the Autoupdate tab's boxes). `bg-background/70` read as a
 * black slab in dark mode, and `bg-card` is the sheet's own surface, so a tile
 * wearing it would have had a border and nothing else.
 */
export const DATA_TILE = "border-border/60 bg-muted/40";

