"use client";

import type { ReactNode } from "react";
import { useIntl } from "react-intl";
import { Trash2 } from "lucide-react";

import { LabelFilter } from "@/components/calendar/LabelFilter";
import { CalendarControlsRow } from "@/components/calendar/CalendarControlsRow";
import { ROW_BOX_CLASS } from "@/components/calendar/controlsRow";
import { StatusSwitch, type StatusOption } from "@/components/calendar/StatusSwitch";
import { PostsDateFilter } from "@/components/post/PostsDateFilter";
import { PostsDensitySwitch } from "@/components/post/PostsDensitySwitch";
import { PostsSearchBar } from "@/components/post/PostsSearchBar";
import type { PostsDensity } from "@/components/post/usePostsDensity";
import { useOverflowCollapse } from "@/components/layout/topbar/useOverflowCollapse";
import type { PostsListStatus } from "@/lib/postsListUrl";
import { cn } from "@/lib/utils";
import { Hint } from "@/components/ui/tooltip";

/** What the line gives up while it overflows, first to last; then it wraps (`CalendarControlsRow`).
 *  `search`: the field narrows; `filter`: Tags to its icon; `date`: the date filter to its icon;
 *  `end`: Remove All to its icon. A phone's row 1: Tags, then Cards | Compact's dropdown, to its icon. */
const COLLAPSE_ORDER = ["search", "filter", "date", "end"] as const;
const PHONE_COLLAPSE_ORDER = ["filter", "densityIcon"] as const;

/** The list's filters: the search, the date range, Cards | Compact. */
export interface DraftsToolbarProps {
  queryParam: string;
  onQueryChange: (q: string) => void;
  dateFrom: string | null;
  dateTo: string | null;
  onDateChange: (from: string | null, to: string | null) => void;
  isRefetching: boolean;
  density: PostsDensity;
  onDensityChange: (density: PostsDensity) => void;
}

interface DraftsTopBarProps extends DraftsToolbarProps {
  /** The open view. */
  status: PostsListStatus;
  onStatusChange: (status: PostsListStatus) => void;
  /** Posts with a delivery still to go out: Scheduled's count (0: none shown). */
  scheduledBadgeTotal: number;
  /** Posts with a delivery that failed: Failed's count, red (0: none shown). */
  failedBadgeTotal: number;
  /** Set on the archived view when it has posts: the row's "Remove All". */
  onRemoveAll?: () => void;
  /** The page's Calendar | List toggle, the row's last control. */
  modeToggle: ReactNode;
}

const BOX_BUTTON_CLASS = cn(
  ROW_BOX_CLASS,
  "tap-target gap-1.5 px-2.5 transition-colors hover:bg-muted/50 hover:text-foreground",
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
);

/**
 * The posts list's controls row (the Calendar page in List mode), on the
 * page's one model (`CalendarControlsRow`): on the left the
 * list's own way to find posts — the search field, the date filter and, in
 * Archive with posts, Remove All; on the right the status dropdown, the
 * calendar's (`StatusSwitch`: All · Drafts · Scheduled · Published · Failed ·
 * Archive, the Scheduled and Failed counts) and Tags, then Cards | Compact in
 * the slot Day | Week | Month takes there, then Calendar | List. A phone: row 1
 * the filters, Cards | Compact's dropdown and the toggle; row 2 the search, stretched,
 * the date and Remove All's icon. No Day | Week | Month here: the list has no
 * period.
 */
export function DraftsTopBar({
  status,
  onStatusChange,
  scheduledBadgeTotal,
  failedBadgeTotal,
  onRemoveAll,
  modeToggle,
  ...toolbar
}: DraftsTopBarProps) {
  const intl = useIntl();
  const options: StatusOption<PostsListStatus>[] = [
    { value: "all", label: intl.formatMessage({ id: "calendar.status_filter.all", defaultMessage: "All" }) },
    { value: "drafts", label: intl.formatMessage({ id: "drafts.topbar.title", defaultMessage: "Drafts" }) },
    {
      value: "scheduled",
      label: intl.formatMessage({ id: "drafts.topbar.scheduled", defaultMessage: "Scheduled" }),
      count: scheduledBadgeTotal > 0 ? scheduledBadgeTotal : null,
    },
    { value: "published", label: intl.formatMessage({ id: "drafts.topbar.published", defaultMessage: "Published" }) },
    {
      value: "failed",
      label: intl.formatMessage({ id: "calendar.status_filter.failed", defaultMessage: "Failed" }),
      count: failedBadgeTotal > 0 ? failedBadgeTotal : null,
      alarm: failedBadgeTotal > 0,
    },
    { value: "archived", label: intl.formatMessage({ id: "drafts.topbar.archive", defaultMessage: "Archive" }) },
  ];
  return (
    <CalendarControlsRow
      steps={COLLAPSE_ORDER}
      phoneSteps={PHONE_COLLAPSE_ORDER}
      resetKey={status}
      mode="list"
      end={modeToggle}
      find={(collapse, phone) =>
        phone ? (
          <PhoneFind toolbar={toolbar} onRemoveAll={onRemoveAll} />
        ) : (
          <>
            <PostsSearchBar
              value={toolbar.queryParam}
              onChange={toolbar.onQueryChange}
              isLoading={toolbar.isRefetching}
              widthClassName={collapse.search ? "w-44" : "w-64"}
            />
            <PostsDateFilter
              from={toolbar.dateFrom}
              to={toolbar.dateTo}
              onChange={toolbar.onDateChange}
              compact={collapse.date}
            />
            {onRemoveAll && <RemoveAllButton onClick={onRemoveAll} iconOnly={collapse.end} />}
          </>
        )
      }
      filters={(collapse) => (
        <>
          <StatusSwitch options={options} value={status} onChange={onStatusChange} testId="posts-status" />
          <LabelFilter compact={collapse.filter} />
        </>
      )}
      display={(collapse, phone) => (
        <PostsDensitySwitch
          value={toolbar.density}
          onChange={toolbar.onDensityChange}
          variant={phone ? "dropdown" : "tabs"}
          iconOnly={collapse.densityIcon}
        />
      )}
    />
  );
}

/** A phone's row 2: the search stretched, then the date (its icon alone while tight) and Remove All's icon. */
function PhoneFind({ toolbar, onRemoveAll }: { toolbar: DraftsToolbarProps; onRemoveAll?: () => void }) {
  const intl = useIntl();
  const { boxRef, contentRef, level } = useOverflowCollapse(1);
  return (
    <div ref={boxRef} className="-mx-1 -my-1 min-w-0 flex-1 overflow-hidden px-1 py-1">
      {/* The field's 9rem is its floor: past it the date gives up its label. */}
      <div ref={contentRef} className="flex w-max min-w-full items-center gap-2 *:shrink-0">
        <PostsSearchBar
          value={toolbar.queryParam}
          onChange={toolbar.onQueryChange}
          isLoading={toolbar.isRefetching}
          placeholder={intl.formatMessage({ id: "posts.search.placeholder_short", defaultMessage: "Search" })}
          widthClassName="w-36 grow"
        />
        <PostsDateFilter from={toolbar.dateFrom} to={toolbar.dateTo} onChange={toolbar.onDateChange} compact={level > 0} />
        {onRemoveAll && <RemoveAllButton onClick={onRemoveAll} iconOnly />}
      </div>
    </div>
  );
}

function RemoveAllButton({ onClick, iconOnly }: { onClick: () => void; iconOnly: boolean }) {
  const intl = useIntl();
  const label = intl.formatMessage({ id: "drafts.topbar.remove_all", defaultMessage: "Remove All" });
  return (
    <Hint content={iconOnly ? label : null}>
      <button
        type="button"
        aria-label={label}
        onClick={onClick}
        className={cn(BOX_BUTTON_CLASS, "text-block-text hover:text-block-text")}
      >
        <Trash2 className="size-3.5" aria-hidden />
        {!iconOnly && <span>{label}</span>}
      </button>
    </Hint>
  );
}
