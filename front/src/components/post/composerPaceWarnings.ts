import { toast } from "sonner"
import type { IntlShape } from "react-intl"
import type { ConnectorResponse } from "@/types/connector"
import type { PaceWarning } from "@/types/scheduled-post"
import { formatClockAt } from "@/components/calendar/timeFormat"
import { accountLabel } from "@/lib/platformNames"

/** "Tue, Nov 18, 2:00 PM" (de "Di., 18. Nov., 14:00"): the reader's language and
 *  the calendar's clock (`formatClockAt`). */
export function formatSlotTime(iso: string, intl: Pick<IntlShape, "formatDate" | "locale">): string {
  const at = new Date(iso)
  return `${intl.formatDate(at, { weekday: "short", month: "short", day: "numeric" })}, ${formatClockAt(at, intl.locale)}`
}

function handleOf(connectors: ConnectorResponse[], id: string): string {
  const connector = connectors.find((item) => item.id === id)
  return connector?.platform_username ? accountLabel(connector) : ""
}

/**
 * A time that breaks an account's posting pace is saved anyway: the user hears
 * it as a warning naming the account and the next time the pace allows.
 */
export function toastPaceWarnings(
  warnings: PaceWarning[] | undefined,
  connectors: ConnectorResponse[],
  intl: IntlShape,
): void {
  for (const warning of warnings ?? []) {
    const values = {
      handle: handleOf(connectors, warning.socialConnectionId),
      time: formatSlotTime(warning.nextAllowedAt, intl),
    }
    const message = warning.code === "daily_post_limit"
      ? intl.formatMessage(
          { id: "composer.pace.daily_post_limit", defaultMessage: "{handle} reaches its daily post limit that day. Saved anyway — the next open time is {time}." },
          values,
        )
      : warning.code === "duplicate_content"
        ? intl.formatMessage(
            { id: "composer.pace.duplicate_content", defaultMessage: "{handle} has the same text scheduled close by. Saved anyway — the next open time is {time}." },
            values,
          )
        : intl.formatMessage(
            { id: "composer.pace.posting_too_often", defaultMessage: "{handle} posts sooner than its pace allows. Saved anyway — the next open time is {time}." },
            values,
          )
    toast.warning(message)
  }
}
