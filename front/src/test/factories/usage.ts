/**
 * The usage snapshot and the structured limit errors. The open edition counts nothing against a plan:
 * its one snapshot is the shape the core's `getUsage` answers. The cloud's plans, credits and limits are
 * its own half of this file.
 */
import type { LimitErrorDetail } from "../../services/api";
import type { getUsage } from "../../services/usage";

import { backendIso, AT_DATE } from "../support/time";

export type UsageSnapshot = Awaited<ReturnType<typeof getUsage>>;

export function usageFixture(overrides: Partial<UsageSnapshot> = {}): UsageSnapshot {
  return {
    enforcement_enabled: false,
    plan: { slug: "open", feature_flags: {} },
    channels: { effective_limit: null, reason: "limit_bypassed", add_cost: 0 },
    metrics: {
      publish_credit_cost: 0,
      x_root_link_surcharge: 0,
      x_posts_left: null,
      x_overage: 0,
      social_accounts: { limit: null },
    },
    ...overrides,
  };
}

/** Every feature on: the open edition has no other state, so it is the same snapshot. */
export const paidUsageFixture = (_plan?: string, overrides: Partial<UsageSnapshot> = {}) => usageFixture(overrides);

export const unenforcedUsageFixture = (overrides: Partial<UsageSnapshot> = {}) => usageFixture(overrides);

/** One counted metric with the numbers a test gives; the open edition counts nothing, so it only carries them. */
export const metricUsage = (used = 0, limit: number | null = 10, reset_at: string | null = null) => ({ used, limit, reset_at });

/** The snapshot's metrics with a test's own laid over them. */
export const usageMetrics = (overrides: Record<string, unknown> = {}) =>
  ({ ...usageFixture().metrics, ...overrides }) as UsageSnapshot["metrics"];

/* ------------------------------------------------------------------ *
 * Structured limit errors (the body, not the HTTP response — see
 * factories/errors.ts for the response wrapper)
 * ------------------------------------------------------------------ */

export function limitDetail(overrides: Partial<LimitErrorDetail> = {}): LimitErrorDetail {
  return {
    code: "credit_limit",
    metric: "credits",
    current: 50,
    limit: 50,
    reset_at: backendIso(new Date(AT_DATE.getTime() + 30 * 86_400_000)),
    upgrade_message: "Limit reached.",
    ...overrides,
  };
}

export const featureLockedDetail = (
  metric = "content_calendar",
  o: Partial<LimitErrorDetail> = {},
): LimitErrorDetail => limitDetail({ code: "feature_locked", metric, current: 0, limit: 0, ...o });
