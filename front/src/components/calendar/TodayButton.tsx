"use client";
import { useIntl } from "react-intl";

import { cn } from "@/lib/utils";
import { ROW_BOX_CLASS } from "./controlsRow";

/**
 * The calendar's Today: back to the period (a phone's Week: the day) holding
 * today, muted and disabled while already there. The controls row's (row 2 on
 * a phone), and a phone Week's day row beside its own ‹ day › stepper.
 */
export function TodayButton({ disabled, onClick, className }: {
  disabled: boolean;
  onClick: () => void;
  className?: string;
}) {
  const intl = useIntl();
  return (
    <button
      type="button"
      data-testid="calendar-today"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        ROW_BOX_CLASS,
        "tap-target px-3 text-foreground transition-colors hover:bg-muted/50",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        "disabled:cursor-default disabled:text-faint disabled:hover:bg-transparent",
        className,
      )}
    >
      {intl.formatMessage({ id: "calendar.period.today", defaultMessage: "Today" })}
    </button>
  );
}
