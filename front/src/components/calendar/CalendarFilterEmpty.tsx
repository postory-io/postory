"use client";

import { useIntl } from "react-intl";

/**
 * The calendar's quiet line when a filter (status, channel or tags) hides every
 * post of the period on screen: the grid stays, the line says
 * why it is empty and clears the filters — the list's `PostsNoSearchResults` words.
 */
export function CalendarFilterEmpty({ onClear }: { onClear: () => void }) {
  const intl = useIntl();
  return (
    <p
      role="status"
      data-testid="calendar-filter-empty"
      className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-line2 bg-panel px-3 py-2 text-sm text-muted-foreground"
    >
      {intl.formatMessage({ id: "calendar.filter_empty.title", defaultMessage: "No posts match these filters" })}
      <button
        type="button"
        onClick={onClear}
        className="font-medium text-foreground underline underline-offset-2 hover:text-spot-text"
      >
        {intl.formatMessage({ id: "posts.no_results.clear_filters", defaultMessage: "Clear filters" })}
      </button>
    </p>
  );
}
