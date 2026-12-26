type WaitingPollModule = typeof import("@/hooks/chat/waitingPoll");

/**
 * The Studio's steady poll without its 2 s pause, which `useChatSession.test` holds on a fake clock:
 *
 *   vi.mock("@/hooks/chat/waitingPoll", async (real) => (await import("./quickWaitingPoll")).quickWaitingPoll(await real()));
 *
 * A file of its own: the kit imports the page, so a factory that imported the kit would wait on itself.
 */
export function quickWaitingPoll(real: WaitingPollModule): WaitingPollModule {
  return { ...real, startWaitingPoll: (options) => real.startWaitingPoll({ ...options, cycleMs: QUICK_CYCLE_MS }) };
}

export const QUICK_CYCLE_MS = 50;
