import { vi } from "vitest";

/**
 * `@/components/billing/BillingLimitProvider`'s context hook under both its names. The
 * test hands over what it watches, read at each render:
 *
 *   vi.mock("@/components/billing/BillingLimitProvider", async () =>
 *     (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits })));
 */
export function billingProviderMock(context: () => Record<string, unknown> = () => ({})) {
  const idle = { openBuyCredits: vi.fn(), openPlans: vi.fn(), openStartNow: vi.fn(), openPlanChange: vi.fn() };
  const useBilling = () => ({ ...idle, ...context() });
  return { useBilling, useBuyCredits: useBilling };
}
