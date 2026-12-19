/**
 * The open edition sells nothing: its billing factories are the usage ones and a
 * subscription with no plan. The cloud's plans, subscriptions, credits and payments are
 * its own half of this file.
 */
import type { SubscriptionInfo } from "../../services/billing";

export * from "./usage";

export const subscriptionFixture = (o: Partial<SubscriptionInfo> = {}): SubscriptionInfo => ({
  access_state: "active",
  subscription_status: null,
  trial: { limited: false, image_max_credits: 0 },
  ...o,
});

/** Read-only: the account looks around and writes drafts. */
export const lapsedSubscription = (o: Partial<SubscriptionInfo> = {}) =>
  subscriptionFixture({ access_state: "lapsed", subscription_status: "canceled", ...o });
