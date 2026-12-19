"use client";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";
import { PostStatusBadge } from "@/components/post/PostStatusBadge";
import { CalendarDraftBadge } from "@/components/post/CalendarDraftBadge";
import { platformName } from "@/lib/platformNames";
import type { CalendarPostItem } from "@/types/calendar";

/**
 * The one status pill of a post card: Draft for an unscheduled draft, "Deleted
 * from X" for a delivery the user deleted from its platform (it still went out,
 * but "Posted" would point at a post that is gone), else the delivery's status.
 * The card shows it in up to three places (mobile header, beside the title, the
 * compact meta row), so the choice lives here once.
 */
export function CardStatusBadge({
  item,
  isDraft,
  overdue,
  className,
}: {
  item: CalendarPostItem;
  isDraft: boolean;
  overdue: boolean;
  className?: string;
}) {
  const intl = useIntl();
  if (isDraft) return <CalendarDraftBadge size="xs" className={className} />;
  if (item.platformDeleted) {
    // PostStatusBadge's xs pill, on the idle dot: a settled, neutral state.
    return (
      <span
        data-testid="deleted-from-platform-badge"
        className={cn(
          "inline-flex items-center gap-1 rounded-lg border border-line2 px-1 py-0.5 text-[10.5px] leading-tight text-foreground-tertiary",
          className,
        )}
      >
        <i aria-hidden className="inline-block size-1.5 shrink-0 rounded-full bg-idle" />
        <span className="truncate">
          {intl.formatMessage(
            { id: "calendar.post_card.deleted_from_platform", defaultMessage: "Deleted from {platform}" },
            { platform: platformName(item.socialConnectionPlatform, "account") },
          )}
        </span>
      </span>
    );
  }
  return (
    <PostStatusBadge
      status={item.status}
      overdue={overdue}
      mode={item.mode}
      failureCode={item.failureCode}
      tiktokInbox={item.status === "published" && !!item.tiktokInbox}
      size="xs"
      className={className}
    />
  );
}
