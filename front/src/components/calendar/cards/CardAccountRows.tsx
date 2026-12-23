"use client";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { atHandle } from "@/lib/platformNames";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";
import type { CalendarPostItem } from "@/types/calendar";
import { CardStatusBadge } from "./CardStatusBadge";
import { PostScheduleActions } from "./PostScheduleActions";
import { isOverdue } from "./usePostCardState";
import { useClientNow } from "@/hooks/useClientNow";

/**
 * A group's accounts on a Day card, one line each: who, its own status, and
 * its own inline actions — Publish now, Cancel, Retry act on one delivery, so
 * a group lists them per account rather than guessing which one is meant.
 */
export function CardAccountRows({
  rows,
  onChanged,
  onDuplicate,
  onReschedule,
  onOpen,
  onPublishFlowChange,
}: {
  rows: CalendarPostItem[];
  onChanged?: (patch?: PostFeedPatch) => void;
  onDuplicate?: (newPostId: string) => void;
  /** "Reschedule" on one account's line: that row alone, never the whole group. */
  onReschedule: (row: CalendarPostItem) => void;
  /** That account's row in the composer (an AI app's approved row retries there). */
  onOpen?: (row: CalendarPostItem) => void;
  /** An account's Publish now flow began or ended (the card holds its peek shut). */
  onPublishFlowChange?: (on: boolean) => void;
}) {
  const now = useClientNow();
  return (
    <ul data-testid="card-account-rows" className="flex flex-col divide-y divide-line2 border-t border-line2">
      {rows.map((r) => (
        <li key={r.id} data-row-id={r.id} className="flex min-w-0 items-center gap-2 py-1">
          <PlatformAvatar
            platform={r.socialConnectionPlatform}
            avatarUrl={r.socialConnectionAvatarUrl}
            username={r.socialConnectionUsername}
            displayName={r.socialConnectionDisplayName}
            size={18}
            deferUntilVisible
          />
          <span className="ltr-run min-w-0 truncate text-[11.5px] text-dim">
            {atHandle(r.socialConnectionUsername, r.socialConnectionPlatform, r.socialConnectionDisplayName)}
          </span>
          <CardStatusBadge item={r} isDraft={false} overdue={isOverdue(r, now)} className="shrink-0" />
          {onChanged && (
            <PostScheduleActions
              item={r}
              postRows={rows}
              onChanged={onChanged}
              onDuplicate={onDuplicate}
              onReschedule={() => onReschedule(r)}
              onOpen={onOpen ? () => onOpen(r) : undefined}
              onPublishFlowChange={onPublishFlowChange}
              className="ml-auto"
            />
          )}
        </li>
      ))}
    </ul>
  );
}
