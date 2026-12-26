import { CREDITS_SPENT_EVENT, notifyCreditsSpent } from "@/services/apiEvents";

export { CREDITS_SPENT_EVENT, notifyCreditsSpent };

export interface ChannelPlanSummary {
  effective_limit: number | null;
  reason: string | null;
}

export type CreditBalance = number | "unlimited";

export interface CreditBalanceDetails {
  available: CreditBalance;
}

const USAGE = {
  enforcement_enabled: false,
  plan: { slug: "open", feature_flags: {} as Record<string, boolean> },
  channels: { effective_limit: null, reason: "limit_bypassed" } as ChannelPlanSummary,
  metrics: {
    publish_credit_cost: 0,
    x_root_link_surcharge: 0,
    x_posts_left: null as number | null,
    x_overage: 0,
    social_accounts: { limit: null as number | null },
  },
};

/** Nothing is counted against a plan. */
export async function getUsage(): Promise<typeof USAGE> {
  return USAGE;
}

export function creditBalanceDetails(_usage: typeof USAGE): CreditBalanceDetails {
  return { available: "unlimited" };
}
