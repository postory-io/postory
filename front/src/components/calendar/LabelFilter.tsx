"use client";
import { useEffect, useState } from "react";
import { ChevronDown, Loader2, RotateCw, Tag } from "lucide-react";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";
import {
  ResponsiveDropdown,
  ResponsiveDropdownCheckboxItem,
  ResponsiveDropdownContent,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown";
import { useCalendarCards } from "./calendarCardsContext";
import { LabelDot } from "@/components/labels/LabelChip";
import { useDeletedLabelIds, usePostLabels } from "@/components/labels/usePostLabels";
import { Hint } from "@/components/ui/tooltip";

/**
 * The toolbar's tag filter: pick any number of the user's labels and the
 * timeline shows only posts carrying any of them (`?labels=`, so a filtered
 * calendar is a link). To-dos are not posts and stay. Hidden until the user
 * has a label, unless a filter from a link is still on. A failed read says so
 * with Try again — never hidden as if the user had no tags.
 */
export function LabelFilter({ compact = false }: { compact?: boolean }) {
  const intl = useIntl();
  const { labelIds, setLabelIds } = useCalendarCards();
  const { labels, loaded, failed, refresh } = usePostLabels();
  const [retrying, setRetrying] = useState(false);
  // A tag deleted in this page leaves the filter (and `?labels=`), never an empty filter.
  const deleted = useDeletedLabelIds();
  useEffect(() => {
    if (labelIds.some((id) => deleted.has(id))) setLabelIds(labelIds.filter((id) => !deleted.has(id)));
  }, [deleted, labelIds, setLabelIds]);
  if (failed) {
    const text = intl.formatMessage({ id: "calendar.label_filter.load_failed", defaultMessage: "Tags didn't load · Try again" });
    return (
      <Hint content={compact ? text : null} wrapperClassName="shrink-0">
        <button
          type="button"
          data-topbar-control
          data-testid="calendar-label-filter-error"
          disabled={retrying}
          aria-label={compact ? text : undefined}
          onClick={() => {
            setRetrying(true);
            void refresh().finally(() => setRetrying(false));
          }}
          className="inline-flex h-9 shrink-0 items-center gap-1 rounded-lg border border-line2 px-2.5 text-xs font-medium text-foreground-tertiary transition-colors hover:bg-muted/50 hover:text-foreground disabled:opacity-60"
        >
          <Tag className="size-3" aria-hidden />
          {!compact && <span>{text}</span>}
          {retrying ? <Loader2 className="size-3 animate-spin" aria-hidden /> : <RotateCw className="size-3" aria-hidden />}
        </button>
      </Hint>
    );
  }
  if (!loaded && labelIds.length === 0) return null;
  if (labels.length === 0 && labelIds.length === 0) return null;

  const selected = new Set(labelIds);
  const toggle = (id: string, on: boolean) => {
    const next = on ? [...labelIds, id] : labelIds.filter((x) => x !== id);
    setLabelIds([...new Set(next)]);
  };
  const title = intl.formatMessage({ id: "calendar.label_filter.title", defaultMessage: "Tags" });
  const active = labelIds.length > 0;
  const triggerLabel = active
    ? intl.formatMessage(
        { id: "calendar.label_filter.active", defaultMessage: "Tags · {count}" },
        { count: labelIds.length },
      )
    : title;

  const trigger = (
    <ResponsiveDropdownTrigger asChild>
      <button
        type="button"
        data-topbar-control
        data-testid="calendar-label-filter"
        aria-label={compact ? triggerLabel : undefined}
        className={cn(
          "inline-flex h-9 shrink-0 items-center gap-1 rounded-lg border border-line2 px-2.5 text-xs font-medium transition-colors",
          // Compact: the row's 36px icon square (with its count while on), as the list's search was.
          compact && !active && "w-9 justify-center px-0",
          active
            ? "bg-muted text-foreground"
            : "text-foreground-tertiary hover:text-foreground hover:bg-muted/50",
        )}
      >
        <Tag className={cn("size-3", compact && "size-3.5")} aria-hidden />
        {!compact && <span>{triggerLabel}</span>}
        {compact && active && <span className="tabular-nums">{labelIds.length}</span>}
        {!compact && <ChevronDown className="size-3 opacity-60" aria-hidden />}
      </button>
    </ResponsiveDropdownTrigger>
  );

  return (
    <ResponsiveDropdown multiSelect>
      {compact ? (
        // A dropdown trigger takes no tooltip props: the hint sits on a span around it.
        <Hint content={triggerLabel} tapToOpen={false}>
          <span className="inline-flex shrink-0">{trigger}</span>
        </Hint>
      ) : (
        trigger
      )}
      <ResponsiveDropdownContent
        title={title}
        align="end"
        className="w-56"
        onClear={active ? () => setLabelIds([]) : undefined}
      >
        {labels.map((label) => (
          <ResponsiveDropdownCheckboxItem
            key={label.id}
            checked={selected.has(label.id)}
            onCheckedChange={(on) => toggle(label.id, on)}
          >
            <span className="flex min-w-0 items-center gap-2">
              <LabelDot label={label} className="size-2" />
              <span className="truncate">{label.name}</span>
            </span>
          </ResponsiveDropdownCheckboxItem>
        ))}
        {active && (
          <button
            type="button"
            onClick={() => setLabelIds([])}
            className="mt-1 w-full border-t border-line2 px-2 py-1.5 text-left text-xs text-foreground-tertiary hover:text-foreground max-md:hidden"
          >
            {intl.formatMessage({ id: "calendar.label_filter.clear", defaultMessage: "Show all posts" })}
          </button>
        )}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  );
}
