"use client";
import { useIntl, type IntlShape } from "react-intl";
import { StatusSwitch } from "./StatusSwitch";
import { STATUS_FILTERS, type CalendarStatusFilter as Filter, type StatusCounts } from "./statusFilter";

function filterLabel(intl: IntlShape, f: Filter): string {
  switch (f) {
    case "scheduled":
      return intl.formatMessage({ id: "calendar.status_filter.scheduled", defaultMessage: "Scheduled" });
    case "drafts":
      return intl.formatMessage({ id: "calendar.status_filter.drafts", defaultMessage: "Drafts" });
    case "published":
      return intl.formatMessage({ id: "calendar.status_filter.posted", defaultMessage: "Published" });
    case "failed":
      return intl.formatMessage({ id: "calendar.status_filter.failed", defaultMessage: "Failed" });
    case "archived":
      // The List's word for it, one entry in both modes.
      return intl.formatMessage({ id: "drafts.topbar.archive", defaultMessage: "Archive" });
    default:
      return intl.formatMessage({ id: "calendar.status_filter.all", defaultMessage: "All" });
  }
}

/**
 * The calendar's status filter: one dropdown (five tabs were
 * too many) — All · Drafts · Scheduled · Published · Failed · Archive, each
 * with how many cards it shows in the window on screen, Failed red above 0;
 * the trigger names the open one, a red dot on it while anything failed.
 */
export function CalendarStatusFilter({
  value,
  onChange,
  counts,
}: {
  value: Filter;
  onChange: (f: Filter) => void;
  /** Null while the window is read. */
  counts: StatusCounts | null;
}) {
  const intl = useIntl();
  const options = STATUS_FILTERS.map((f) => ({
    value: f,
    label: filterLabel(intl, f),
    count: counts?.[f] ?? null,
    alarm: f === "failed" && (counts?.failed ?? 0) > 0,
  }));
  return <StatusSwitch options={options} value={value} onChange={onChange} testId="calendar-status" />;
}
