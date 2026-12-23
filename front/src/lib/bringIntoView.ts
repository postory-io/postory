/** Each look past the smooth scroll before it. */
const LOOKS_MS = [0, 900, 1900];
/** What the user moves by: from then on the page is theirs. */
const USER_INPUT = ["wheel", "touchmove", "pointerdown", "keydown"] as const;

/**
 * Scrolls an element to the middle, and again once what loads around it (pictures, rows that land later) has moved
 * it: one smooth scroll aims at where it stood at the start and stops short. Ends at the user's first input.
 * Returns the way to stop it.
 */
export function bringIntoView(find: () => Element | null | undefined): () => void {
  let timers: number[] = [];
  const stop = () => {
    timers.forEach((timer) => window.clearTimeout(timer));
    timers = [];
    USER_INPUT.forEach((name) => window.removeEventListener(name, stop, true));
  };
  const look = () => find()?.scrollIntoView({ block: "center", behavior: "smooth" });
  USER_INPUT.forEach((name) => window.addEventListener(name, stop, { capture: true, passive: true }));
  timers = LOOKS_MS.map((ms, i) => window.setTimeout(() => {
    look();
    if (i === LOOKS_MS.length - 1) stop();
  }, ms));
  return stop;
}
