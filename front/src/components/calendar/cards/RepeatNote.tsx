"use client";
import { Repeat } from "lucide-react";
import { useIntl, type IntlShape } from "react-intl";
import { cn } from "@/lib/utils";
import { Hint } from "@/components/ui/tooltip";

/** `repeat_interval` (`services/posts/repeat.INTERVALS`) in words. */
export function repeatIntervalText(interval: string, intl: IntlShape): string {
  switch (interval) {
    case "1d":
      return intl.formatMessage({ id: "calendar.repeat.daily", defaultMessage: "Repeats daily" });
    case "3d":
      return intl.formatMessage({ id: "calendar.repeat.every_3_days", defaultMessage: "Repeats every 3 days" });
    case "1w":
      return intl.formatMessage({ id: "calendar.repeat.weekly", defaultMessage: "Repeats weekly" });
    case "2w":
      return intl.formatMessage({ id: "calendar.repeat.every_2_weeks", defaultMessage: "Repeats every 2 weeks" });
    case "1m":
      return intl.formatMessage({ id: "calendar.repeat.monthly", defaultMessage: "Repeats monthly" });
    default:
      return intl.formatMessage({ id: "calendar.repeat.repeats", defaultMessage: "Repeats" });
  }
}

/** "Repeats daily · until Nov 30" — the whole line, for the note and a title. */
export function repeatText(interval: string, until: string | null | undefined, intl: IntlShape): string {
  const base = repeatIntervalText(interval, intl);
  if (!until) return base;
  const d = new Date(until);
  if (Number.isNaN(d.getTime())) return base;
  const date = d.toLocaleDateString(intl.locale, { month: "short", day: "numeric" });
  return intl.formatMessage(
    { id: "calendar.repeat.until", defaultMessage: "{repeats} · until {date}" },
    { repeats: base, date },
  );
}

/**
 * On a repeating series' origin: how often it repeats and until when. Read
 * only — setting or clearing it is the composer's. The compact card has no
 * room for the line, so it shows the glyph with the line as its hint.
 */
export function RepeatNote({
  interval,
  until,
  iconOnly = false,
  className,
}: {
  interval: string | null | undefined;
  until?: string | null;
  iconOnly?: boolean;
  className?: string;
}) {
  const intl = useIntl();
  if (!interval) return null;
  const text = repeatText(interval, until, intl);
  if (iconOnly) {
    return (
      <Hint content={text} tapToOpen={false}>
        <span
          data-testid="repeat-note"
          className={cn("inline-flex shrink-0 text-foreground-tertiary", className)}
          aria-label={text}
        >
          <Repeat className="size-3" />
        </span>
      </Hint>
    );
  }
  return (
    <div
      data-testid="repeat-note"
      className={cn("inline-flex min-w-0 items-center gap-1 truncate text-foreground-tertiary", className)}
    >
      <Repeat className="size-3 shrink-0" aria-hidden />
      <span className="truncate">{text}</span>
    </div>
  );
}
