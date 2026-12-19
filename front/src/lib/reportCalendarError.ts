import { reportClientError } from "./reportClientError";

/**
 * Calendar-flavoured wrapper around {@link reportClientError} — same filtering
 * (ApiError / fetch network TypeError / AbortError are already tracked
 * elsewhere and are skipped), just prefixed so product analytics groups calendar issues.
 *
 * @param context short label of the operation, e.g. "move post"
 * @param e       the caught error
 */
export function reportCalendarError(context: string, e: unknown): void {
  reportClientError(`[calendar] ${context}`, e);
}
