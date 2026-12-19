/**
 * One control height in the bar — and in a page's own control row under it
 * (the calendar list's) — 36px (`h-9`), whatever size the page gave the
 * control, so no page has to remember it. Scoped to the element that carries
 * it, so the same controls keep their own size elsewhere in the page body. A shadcn `Button` matches by `data-variant` + `data-size`,
 * never its `data-slot`: a Radix trigger rendered `asChild` (dropdown, popover,
 * tooltip) passes its own `data-slot` down, and Button spreads props after its
 * `data-slot="button"`, so a wrapped Button reads `dropdown-menu-trigger`
 * (the bell, All accounts, Filter by date, Pause). Icon buttons stay square.
 * Inputs, selects and tab lists match by `data-slot`; tab triggers fill their
 * list's inner box. A plain element opts in with `data-topbar-control`. A panel that renders inside the header
 * rather than in a portal (the Setup popover) carries `data-topbar-panel`, and
 * nothing in it is resized. Stamps and badges are left at their size; the
 * bar's `items-center` centres them.
 *
 * One text size too (G2): every text control — button, link, label, input —
 * reads `text-sm` in the bar, whatever the page gave it. Only those elements
 * themselves: a badge or stamp is a `span` and keeps its own size.
 */
export const BAR_CONTROL_CLASS = [
  "[&_:is(button,a,label,input):not([data-topbar-panel]_*)]:text-sm!",
  "[&_:is([data-variant][data-size],[data-slot=input],[data-slot=select-trigger],[data-slot=tabs-list],[data-topbar-control]):not([data-topbar-panel]_*)]:h-9!",
  "[&_[data-variant]:is([data-size=icon],[data-size=icon-sm],[data-size=icon-xs],[data-size=icon-lg]):not([data-topbar-panel]_*)]:w-9!",
  "[&_[data-slot=tabs-trigger]:not([data-topbar-panel]_*)]:self-stretch!",
  "[&_[data-slot=tabs-trigger]:not([data-topbar-panel]_*)]:py-0!",
].join(" ");
