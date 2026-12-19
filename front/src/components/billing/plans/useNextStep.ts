import type { BuyCreditsOptions } from "@/components/billing/BillingLimitProvider";

export interface NextStep {
  kind: string;
  text: string;
  label: string;
  act: (opts?: BuyCreditsOptions) => void;
  freeTrial?: { label: string; act: () => void };
}

const NOTHING: NextStep = { kind: "none", text: "", label: "", act: () => {} };

/** No plan or credits to point a refusal at. */
export function useNextStep(_options: { enabled?: boolean; trialLimit?: boolean; biggerPlan?: string | boolean } = {}): NextStep {
  return NOTHING;
}
