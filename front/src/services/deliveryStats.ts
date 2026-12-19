import { apiRequest } from "./api"

/**
 * One published delivery's saved numbers — the calendar's stats popover, over
 * `GET /api/v1/scheduled-posts/{id}/stats` (`back/app/services/delivery_stats.py`).
 * `views` is null on Bluesky (it has none), never a 0. Hand-typed until the
 * contract is regenerated.
 */

export interface DeliveryStatsTotals {
  views: number | null
  likes: number
  replies: number
  reposts: number
  quotes: number
}

export interface DeliveryStatsDay {
  date: string
  views?: number | null
  likes: number | null
  replies: number | null
  reposts: number | null
  quotes: number | null
  engagement: number | null
}

export interface DeliveryStats {
  scheduledPostId: string
  platform: string | null
  viewsAvailable: boolean
  metricsAvailable: boolean
  totals: DeliveryStatsTotals | null
  metricsAsOf: string | null
  days: number
  daily: DeliveryStatsDay[]
  historySince: string | null
}

interface BackendDeliveryStats {
  scheduled_post_id: string
  platform: string | null
  views_available: boolean
  metrics_available: boolean
  totals: DeliveryStatsTotals | null
  metrics_as_of: string | null
  days: number
  daily: DeliveryStatsDay[]
  history_since: string | null
}

/**
 * One request per delivery at a time: a second ask while the first is in
 * flight (React's dev double effect, a quick re-open) shares its answer.
 */
const inflight = new Map<string, Promise<DeliveryStats>>()

export function getDeliveryStats(scheduledPostId: string, days = 30): Promise<DeliveryStats> {
  const key = `${scheduledPostId}:${days}`
  const pending = inflight.get(key)
  if (pending) return pending
  const request = fetchDeliveryStats(scheduledPostId, days).finally(() => inflight.delete(key))
  inflight.set(key, request)
  return request
}

async function fetchDeliveryStats(scheduledPostId: string, days: number): Promise<DeliveryStats> {
  const r = await apiRequest<BackendDeliveryStats>(
    `/api/v1/scheduled-posts/${scheduledPostId}/stats?days=${days}`,
  )
  return {
    scheduledPostId: r.scheduled_post_id,
    platform: r.platform,
    viewsAvailable: r.views_available,
    metricsAvailable: r.metrics_available,
    totals: r.totals,
    metricsAsOf: r.metrics_as_of,
    days: r.days,
    daily: r.daily,
    historySince: r.history_since,
  }
}
