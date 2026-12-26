/**
 * How long a page polls one running import before it calls it stalled: 30 minutes rather than the server checker's 9,
 * for a 1,000 + 1,000 import legitimately walks ~100 provider pages. Counted in VISIBLE time, not wall clock: a tab
 * left in the background for an hour comes back to a live poll, not to a run declared stalled while nobody watched.
 */
export const MAX_ACTIVE_POLL_MS = 30 * 60 * 1000;
