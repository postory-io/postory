import { useCallback } from "react"
import { useIntl } from "react-intl"
import { delayParts } from "@/lib/partDelay"

/** "5 min", "1 h", "1 h 30 min" — or, short, "5m", "1h" for the preset chips. */
export function useFormatDelay(): (seconds: number, short?: boolean) => string {
  const { formatMessage } = useIntl()
  return useCallback((seconds: number, short = false) => {
    const { hours, minutes } = delayParts(seconds)
    if (short) {
      return hours > 0
        ? formatMessage({ id: "composer.delay.short_hours", defaultMessage: "{hours}h" }, { hours })
        : formatMessage({ id: "composer.delay.short_minutes", defaultMessage: "{minutes}m" }, { minutes })
    }
    if (hours > 0 && minutes > 0) {
      return formatMessage(
        { id: "composer.delay.hours_minutes", defaultMessage: "{hours} h {minutes} min" },
        { hours, minutes },
      )
    }
    if (hours > 0) {
      return formatMessage({ id: "composer.delay.hours", defaultMessage: "{hours} h" }, { hours })
    }
    return formatMessage({ id: "composer.delay.minutes", defaultMessage: "{minutes} min" }, { minutes })
  }, [formatMessage])
}
