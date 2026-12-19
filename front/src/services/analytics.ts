import { apiRequest } from "./api";
import type { components } from "@/types/api.generated";

/** `GET /api/analytics/overview` — one account's `/analytics` page (back/app/schemas/analytics.py). */
export type AnalyticsOverview = components["schemas"]["AnalyticsOverview"];
export type AnalyticsTopPost = components["schemas"]["AnalyticsTopPost"];
export type AnalyticsHour = components["schemas"]["AnalyticsHour"];
export type AnalyticsFormat = components["schemas"]["AnalyticsFormat"];
export type AnalyticsAccountDay = components["schemas"]["AnalyticsAccountDay"];

/** The periods the page offers (`analytics_overview.OVERVIEW_DAYS`). */
export const ANALYTICS_DAYS = [7, 30, 90, 365, 730] as const;
export type AnalyticsDays = (typeof ANALYTICS_DAYS)[number];

export async function getAnalyticsOverview(
  connectionId: string,
  days: AnalyticsDays,
): Promise<AnalyticsOverview> {
  const params = new URLSearchParams({ connection_id: connectionId, days: String(days) });
  return apiRequest<AnalyticsOverview>(`/api/analytics/overview?${params.toString()}`, { method: "GET" });
}
