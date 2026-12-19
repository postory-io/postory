/**
 * The steady cadence of a `waitForTurnEnd` chat: one cycle at a
 * time, each reading the task status with a server-side wait (`wait_ms`) beside the
 * transcript. The status answers the moment the turn ends, so a finished turn shows
 * at once instead of on the next 2 s tick. A cycle starts no sooner than `cycleMs`
 * after the previous one began, so the chat sends no more requests than the 2 s
 * interval did; none overlap.
 */

/** How long one status read asks the server to wait for the turn's end. */
export const STATUS_WAIT_MS = 2000;
/** A cycle that has not returned by then (a hung request) is taken over by a new one. */
const STALL_MS = STATUS_WAIT_MS + 8000;

export interface WaitingPoll {
  /** Read now: at once between cycles, else right after the one in flight. */
  pollNow: () => void;
  stop: () => void;
}

export function startWaitingPoll({ isCurrent, poll, cycleMs }: {
  /** False once the poll loop this belongs to has ended. */
  isCurrent: () => boolean;
  /** One status-and-transcript read, the status waiting up to `waitMs`. */
  poll: (waitMs: number) => Promise<unknown>;
  cycleMs: number;
}): WaitingPoll {
  let cycle = 0;
  let inFlight = false;
  let again = false;
  let stopped = false;
  let next: ReturnType<typeof setTimeout> | null = null;
  let stall: ReturnType<typeof setTimeout> | null = null;
  const live = () => !stopped && isCurrent();

  const run = async () => {
    if (!live()) return;
    const mine = ++cycle;
    inFlight = true;
    again = false;
    const began = Date.now();
    stall = setTimeout(() => { if (cycle === mine) void run(); }, STALL_MS);
    await poll(STATUS_WAIT_MS);
    if (cycle !== mine) return; // taken over after a stall
    if (stall) clearTimeout(stall);
    inFlight = false;
    if (!live()) return;
    next = setTimeout(run, again ? 0 : Math.max(0, cycleMs - (Date.now() - began)));
  };

  void run();
  return {
    pollNow: () => {
      if (!live()) return;
      if (inFlight) {
        again = true;
        return;
      }
      if (next) clearTimeout(next);
      void run();
    },
    stop: () => {
      stopped = true;
      if (next) clearTimeout(next);
      if (stall) clearTimeout(stall);
    },
  };
}
