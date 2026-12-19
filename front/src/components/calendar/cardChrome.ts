// Shared interactive-card chrome for calendar surfaces.
// Keeps hover, focus, and motion consistent across Today / Day / Week / Month / List / History.
export const CALENDAR_CARD_INTERACTIVE = [
  "transition-[color,background-color,border-color,box-shadow,translate] duration-150",
  // A post card lifts a pixel under a lime rule on hover (the calendar
  // redesign, plans/calendar-redesign.md "State chrome"); still on reduced motion.
  "hover:border-spot-text hover:-translate-y-px hover:shadow-card motion-reduce:hover:translate-y-0",
  "focus-visible:outline-none focus-visible:border-spot-text focus-visible:ring-1 focus-visible:ring-spot-text",
].join(" ");

export const CALENDAR_SLOT_INTERACTIVE = [
  "transition-colors duration-150",
  "hover:bg-spot-text/[0.04]",
  "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-spot-text",
].join(" ");
