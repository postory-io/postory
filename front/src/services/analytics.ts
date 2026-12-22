import { apiRequest } from "./api";
import type { components } from "@/types/api.generated";

/** `GET /api/analytics/overview` — one account's `/analytics` page (back/app/schemas/analytics.py). */
export type AnalyticsOverview = components["schemas"]["AnalyticsOverview"];
export type AnalyticsTopPost = components["schemas"]["AnalyticsTopPost"];
export type AnalyticsHour = components["schemas"]["AnalyticsHour"];
export type AnalyticsFormat = components["schemas"]["AnalyticsFormat"];
export type AnalyticsAccountDay = components["schemas"]["AnalyticsAccountDay"];

/** The periods the page offers: one day (the API's `day`), or days back from today (`analytics_overview.OVERVIEW_DAYS`). */
export const ANALYTICS_PERIODS = ["today", "yesterday", 7, 30, 90, 365] as const;
export type AnalyticsPeriod = (typeof ANALYTICS_PERIODS)[number];

export async function getAnalyticsOverview(
  connectionId: string,
  period: AnalyticsPeriod,
): Promise<AnalyticsOverview> {
  const params = new URLSearchParams({ connection_id: connectionId, [typeof period === "number" ? "days" : "day"]: String(period) });
  return apiRequest<AnalyticsOverview>(`/api/analytics/overview?${params.toString()}`, { method: "GET" });
}
