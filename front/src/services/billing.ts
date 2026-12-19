export type PurchaseBlock = "payment_due" | "trial" | "plan_required";

export interface SubscriptionInfo {
  access_state?: string | null;
  subscription_status?: string | null;
  trial: { limited: boolean; image_max_credits: number };
}

/** Nobody subscribes to anything here. */
export async function getSubscription(): Promise<SubscriptionInfo> {
  return { trial: { limited: false, image_max_credits: 0 } };
}
