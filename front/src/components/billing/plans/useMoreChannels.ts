import type { ChannelPlanSummary } from "@/services/usage";

const nothing = async (_read?: ChannelPlanSummary | null): Promise<void> => {};

/** No channel is over a limit here. */
export function useMoreChannels(): typeof nothing {
  return nothing;
}
