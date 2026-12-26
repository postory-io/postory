"use client";

import { RotateCw } from "lucide-react";
import { useIntl } from "react-intl";

/** Posts that could not be read: what failed and Retry, never an empty state (the grid's and the list's). */
export function CalendarLoadError({ title, onRetry, testId }: { title: string; onRetry: () => void; testId: string }) {
  const intl = useIntl();
  return (
    <div
      role="alert"
      data-testid={testId}
      className="flex flex-col items-center gap-3 rounded-xl border border-line2 bg-panel px-4 py-10 text-center"
    >
      <p className="text-sm font-medium text-foreground">{title}</p>
      <button
        type="button"
        onClick={onRetry}
        className="tap-target inline-flex h-8 items-center gap-1.5 rounded-lg border border-line2 bg-background px-3 text-sm hover:border-spot-text hover:text-spot-text"
      >
        <RotateCw className="size-3.5" aria-hidden />
        {intl.formatMessage({ id: "calendar.load_error.retry", defaultMessage: "Retry" })}
      </button>
    </div>
  );
}
