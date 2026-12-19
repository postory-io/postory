import { ApiError, isLimitErrorDetail, type LimitErrorDetail } from "@/services/api";

/**
 * A send blocked by a plan limit comes back as a structured 429/403 with a
 * `detail.code` (e.g. credit_limit). Callers surface these as a friendly in-chat
 * upgrade notice rather than a generic red "failed" error.
 */
export function extractLimitDetail(err: unknown): LimitErrorDetail | null {
  if (
    err instanceof ApiError &&
    (err.status === 429 || err.status === 403) &&
    isLimitErrorDetail(err.detailData)
  ) {
    return err.detailData;
  }
  return null;
}

