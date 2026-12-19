import type { ReactNode } from "react";

export interface BuyCreditsOptions {
  neededCredits?: number;
  returnPath?: string;
}

const NOTHING_TO_BUY = {
  openBuyCredits: (_opts?: BuyCreditsOptions): void => {},
  openPlans: (): void => {},
  openStartNow: (_from?: string): void => {},
  openPlanChange: (_plan: string): void => {},
};

/** Nothing is sold and nothing is limited here. */
export function BillingLimitProvider({ children }: { children: ReactNode }) {
  return <>{children}</>;
}

export function useBuyCredits(): typeof NOTHING_TO_BUY {
  return NOTHING_TO_BUY;
}

export const useBilling = useBuyCredits;
