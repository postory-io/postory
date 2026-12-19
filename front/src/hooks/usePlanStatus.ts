import type { SubscriptionInfo } from "@/services/billing";

export interface PlanStatusValue {
  status: SubscriptionInfo | null;
  failed: boolean;
  refresh: () => Promise<SubscriptionInfo | null>;
}

const NO_PLAN: PlanStatusValue = { status: null, failed: false, refresh: async () => null };

export function usePlanStatus(_options: { enabled?: boolean; live?: boolean } = {}): PlanStatusValue {
  return NO_PLAN;
}

export function needsPlanFirst(_status: SubscriptionInfo | null): boolean {
  return false;
}
