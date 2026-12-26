"use client";

import { useEffect, useEffectEvent, useState } from "react";
import { isApprovedRearm } from "../move/dropTime";
import { useIntl } from "react-intl";
import { Ban, CalendarClock, Check, Copy, RefreshCw, Send, SkipForward, Trash2 } from "lucide-react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { usePostScheduleActions } from "./usePostScheduleActions";
import { PostScheduleDialogs } from "./PostScheduleDialogs";
import { DeleteFromPlatformDialog } from "@/components/post/DeleteFromPlatformDialog";
import { usePublishNowCheck } from "@/components/post/publishNowGuard";
import { deliveryIdOf } from "@/lib/calendarTimelineItems";
import { cardMenuOptions } from "./CardActionsMenu";
import { platformName } from "@/lib/platformNames";
import type { PostScheduleActionsProps } from "./postScheduleEligibility";

/**
 * Inline schedule controls for a calendar post card:
 * - a still-scheduled (pending) post gets a "publish now" button (publishes
 *   immediately instead of at the scheduled time) and "Cancel on {network}" —
 *   both ask for confirmation; that cancel marks this one delivery cancelled
 *   (it stays on the timeline). "Cancel schedule", the whole post, is the
 *   card's menu and peek (`useCardDelete`);
 * - a cancelled/skipped post gets "Move to Drafts" first (drops its schedule
 *   rows so the post returns to Drafts and can reappear on the timeline), then
 *   "reschedule", then "remove";
 * - an already-cancelled/skipped/failed post gets a "remove" button that
 *   deletes it for good (with confirmation);
 * - a failed post additionally gets "retry" (re-queues it to publish shortly)
 *   and, when wired, "reschedule" (opens the editor to pick a new time).
 * Self-contained: owns the confirm dialogs, busy state, API calls + toasts, and
 * calls `onChanged` so the parent can refetch. Renders nothing for other states.
 */
export function PostScheduleActions(props: PostScheduleActionsProps) {
  const intl = useIntl();
  const { className } = props;
  const controller = usePostScheduleActions(props);
  const checkPublishNow = usePublishNowCheck();
  const { canPublish, canMarkPublished, canCancel, canSkip, canRetry, canReschedule, canRemove, canDuplicate, holdsPublishedParts, busy, stop, blockWrite, blockDraft,
    openPublish, setConfirmOpen, setSkipOpen, setRetryOpen, setRemoveOpen, setMarkDoneOpen,
    openReschedule, doDuplicate } = controller;
  const [platformDeleteOpen, setPlatformDeleteOpen] = useState(false);
  // A group card's per-account Publish now reads the client's approval first:
  // the card holds its peek shut until the flow ends, or a hover peek opened in
  // the read's gap covers the confirm.
  const flowChanged = useEffectEvent((on: boolean) => props.onPublishFlowChange?.(on));
  useEffect(() => {
    if (!controller.publishFlow) return;
    flowChanged(true);
    return () => flowChanged(false);
  }, [controller.publishFlow]);
  // A published delivery can be deleted from its platform; the
  // dialog says when the network does not allow it yet (Threads). One rule
  // with the card's menu.
  const platform = props.item.socialConnectionPlatform ?? "";
  const { canDeleteFromPlatform } = cardMenuOptions(props.item);
  if (!canPublish && !canMarkPublished && !canCancel && !canSkip && !canRetry &&
      !canReschedule && !canRemove && !canDuplicate && !canDeleteFromPlatform) return null;
  // Circular outline buttons: a size-6 ring with a size-3 icon. Each keeps a
  // semantic hover tint so publish / cancel / remove stay distinguishable.
  const btn =
    "shrink-0 size-6 pointer-coarse:size-9 border grid place-items-center transition-all duration-150 disabled:opacity-40 disabled:pointer-events-none";
  const publishTone =
    "border-line2 bg-background text-foreground/80 hover:border-spot-text hover:bg-spot-text/10 hover:text-spot-text";
  const cancelTone =
    "border-line2 bg-background text-foreground/80 hover:border-foreground hover:bg-background-secondary";
  const removeTone =
    "border-line2 bg-background text-foreground/80 hover:border-destructive hover:bg-destructive/10 hover:text-block-text";
  const skipTone =
    "border-line2 bg-background text-foreground/80 hover:border-foreground hover:bg-background-secondary";
  // "Mark as published" — a positive, done-it action (green tint on hover).
  const markDoneTone =
    "border-line2 bg-background text-foreground/80 hover:border-run hover:bg-run/10 hover:text-run-text";
  const duplicateTone =
    "border-line2 bg-background text-foreground/80 hover:border-spot-text hover:bg-spot-text/10 hover:text-spot-text";
  const retryTone =
    "border-line2 bg-background text-foreground/80 hover:border-spot-text hover:bg-spot-text/10 hover:text-spot-text";

  const publishNowLabel = intl.formatMessage({ id: "calendar.post_actions.publish_now", defaultMessage: "Publish now" });
  const cancelLabel = holdsPublishedParts
    ? intl.formatMessage({ id: "calendar.post_actions.stop_the_rest", defaultMessage: "Stop the rest" })
    // One delivery: "Cancel schedule" is the whole post's act (the card's menu).
    : intl.formatMessage(
        { id: "calendar.post_actions.cancel_on", defaultMessage: "Cancel on {network}" },
        { network: platformName(platform, intl.formatMessage({ id: "schedule_section.account_fallback", defaultMessage: "Channel" })) },
      );
  const skipLabel = intl.formatMessage({ id: "calendar.post_actions.skip_reminder", defaultMessage: "Skip reminder" });
  const retryLabel = intl.formatMessage({ id: "calendar.post_actions.retry", defaultMessage: "Retry" });
  const rescheduleLabel = intl.formatMessage({ id: "calendar.post_actions.reschedule", defaultMessage: "Reschedule" });
  const removePostLabel = intl.formatMessage({ id: "calendar.post_actions.remove_post", defaultMessage: "Remove post" });
  const duplicateLabel = intl.formatMessage({ id: "calendar.post_actions.duplicate_to_draft", defaultMessage: "Duplicate to draft" });
  const markPublishedLabel = intl.formatMessage({ id: "calendar.post_actions.mark_published", defaultMessage: "Mark as published" });
  const deleteFromPlatformLabel = intl.formatMessage(
    { id: "calendar.post_actions.delete_from_platform", defaultMessage: "Delete from {platform}" },
    { platform: platformName(platform, "account") },
  );

  return (
    <div className={cn("flex items-center gap-1", className)} onClick={stop}>
      {canPublish && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={busy}
              aria-label={publishNowLabel}
              onClick={(e) => {
                stop(e);
                if (blockWrite()) return;
                // An account that needs a reconnect says so instead of a confirm.
                if (!checkPublishNow(props.item.socialConnectionId)) return;
                openPublish();
              }}
              className={cn(btn, publishTone)}
            >
              <Send className="size-3" strokeWidth={2.5} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top">{publishNowLabel}</TooltipContent>
        </Tooltip>
      )}

      {canCancel && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={busy}
              aria-label={cancelLabel}
              onClick={(e) => {
                stop(e);
                if (blockDraft()) return;
                setConfirmOpen(true);
              }}
              className={cn(btn, cancelTone)}
            >
              <Ban className="size-3" strokeWidth={2.5} />
            </button>
          </TooltipTrigger>
<TooltipContent side="top">{cancelLabel}</TooltipContent>
        </Tooltip>
      )}

      {canSkip && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={busy}
              aria-label={skipLabel}
              onClick={(e) => {
                stop(e);
                if (blockWrite()) return;
                setSkipOpen(true);
              }}
              className={cn(btn, skipTone)}
            >
              <SkipForward className="size-3" strokeWidth={2.5} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top">{skipLabel}</TooltipContent>
        </Tooltip>
      )}

      {canRetry && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={busy}
              aria-label={retryLabel}
              onClick={(e) => {
                stop(e);
                if (blockWrite()) return;
                // Approved in an AI app: the composer shows the copy a retry sends.
                // It opens on the account, so the server is asked first: it
                // refuses outright when that account has another active delivery
                // of the post (the composer would focus that one), else answers
                // approved_copy_review and the composer opens.
                if (isApprovedRearm(props.item) && props.onOpen) void controller.doRetry();
                else setRetryOpen(true);
              }}
              className={cn(btn, retryTone)}
            >
              <RefreshCw className="size-3" strokeWidth={2.5} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top">{retryLabel}</TooltipContent>
        </Tooltip>
      )}

      {canReschedule && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={busy}
              aria-label={rescheduleLabel}
              onClick={openReschedule}
              className={cn(btn, skipTone)}
            >
              <CalendarClock className="size-3" strokeWidth={2.5} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top">{rescheduleLabel}</TooltipContent>
        </Tooltip>
      )}

      {canRemove && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={busy}
              aria-label={removePostLabel}
              onClick={(e) => {
                stop(e);
                if (blockDraft()) return;
                setRemoveOpen(true);
              }}
              className={cn(btn, removeTone)}
            >
              <Trash2 className="size-3" strokeWidth={2.5} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top">{removePostLabel}</TooltipContent>
        </Tooltip>
      )}

      {canDuplicate && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={busy}
              aria-label={duplicateLabel}
              onClick={doDuplicate}
              className={cn(btn, duplicateTone)}
            >
              <Copy className="size-3" strokeWidth={2.5} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top">{duplicateLabel}</TooltipContent>
        </Tooltip>
      )}

      {/* "Mark as published" sits last. */}
      {canMarkPublished && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={busy}
              aria-label={markPublishedLabel}
              onClick={(e) => {
                stop(e);
                if (blockWrite()) return;
                setMarkDoneOpen(true);
              }}
              className={cn(btn, markDoneTone)}
            >
              <Check className="size-3" strokeWidth={2.5} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top">{markPublishedLabel}</TooltipContent>
        </Tooltip>
      )}

      {canDeleteFromPlatform && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={busy}
              aria-label={deleteFromPlatformLabel}
              onClick={(e) => {
                stop(e);
                setPlatformDeleteOpen(true);
              }}
              className={cn(btn, removeTone)}
            >
              <Trash2 className="size-3" strokeWidth={2.5} />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top">{deleteFromPlatformLabel}</TooltipContent>
        </Tooltip>
      )}

      <PostScheduleDialogs controller={controller} />
      {canDeleteFromPlatform && (
        <DeleteFromPlatformDialog
          postId={props.item.postId}
          deliveryId={deliveryIdOf(props.item)}
          open={platformDeleteOpen}
          onOpenChange={setPlatformDeleteOpen}
          onDeleted={() => props.onChanged?.()}
        />
      )}
    </div>
  );
}
