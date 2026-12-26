"use client";
import { useState } from "react";
import { ArrowRight } from "lucide-react";
import { useIntl } from "react-intl";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn } from "@/lib/utils";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";
import type { CalendarPostItem } from "@/types/calendar";
import { CalendarPostCard } from "./CalendarPostCard";

/**
 * "+N more" under a full cell: a popover listing every card of the cell as a
 * compact row (a cell never grows to fit them), and — on a Month day — "Open
 * day" for the Day view of it.
 */
export function MorePostsPopover({
  items,
  hidden,
  title,
  onItemClick,
  onChanged,
  onDuplicate,
  onOpenDay,
  className,
}: {
  /** Every card of the cell, in order. */
  items: CalendarPostItem[];
  /** How many of them the cell could not show. */
  hidden: number;
  /** The popover's heading: the day (and hour). */
  title: string;
  onItemClick: (item: CalendarPostItem) => void;
  /** The grid's own: a card's act here (Archive, Duplicate) repaints the grid like one in a cell. */
  onChanged?: (patch?: PostFeedPatch) => void;
  onDuplicate?: (newPostId: string) => void;
  onOpenDay?: () => void;
  className?: string;
}) {
  const intl = useIntl();
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="calendar-more-posts"
          // What it holds, so a `?focus=` link can open it on a post the cell could not show.
          data-date={items[0]?.date}
          data-post-ids={items.map((it) => it.postId).join(" ")}
          onClick={(e) => e.stopPropagation()}
          className={cn(
            "tap-target self-start rounded px-1 text-[11px] font-medium text-dim transition-colors hover:text-spot-text cursor-pointer",
            className,
          )}
        >
          {intl.formatMessage({ id: "calendar.month.more", defaultMessage: "+{count} more" }, { count: hidden })}
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="w-72 p-2"
        onClick={(e) => e.stopPropagation()}
        // The list takes the focus, not its first card: a focused card opens its own preview.
        onOpenAutoFocus={(e) => {
          e.preventDefault();
          (e.currentTarget as HTMLElement | null)?.focus({ preventScroll: true });
        }}
        data-testid="calendar-more-posts-popover"
      >
        <div className="mb-1.5 flex items-center justify-between gap-2 px-0.5">
          <span className="truncate text-xs font-semibold text-foreground">{title}</span>
          {onOpenDay && (
            <button
              type="button"
              data-testid="calendar-open-day"
              onClick={() => {
                setOpen(false);
                onOpenDay();
              }}
              className="tap-target inline-flex shrink-0 items-center gap-1 text-[11.5px] pointer-coarse:min-h-8 text-dim hover:text-spot-text"
            >
              {intl.formatMessage({ id: "calendar.month.open_day", defaultMessage: "Open day" })}
              <ArrowRight className="size-3" aria-hidden />
            </button>
          )}
        </div>
        <div className="flex max-h-80 flex-col gap-1 overflow-y-auto [&>*]:shrink-0">
          {items.map((it) => (
            <CalendarPostCard
              key={`more-${it.id}`}
              item={it}
              layout="row"
              onClick={(item) => {
                setOpen(false);
                onItemClick(item);
              }}
              onChanged={onChanged}
              onDuplicate={onDuplicate}
            />
          ))}
        </div>
      </PopoverContent>
    </Popover>
  );
}
