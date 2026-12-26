"use client";
import { useEffect, useEffectEvent, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { Archive, ArrowLeft, BarChart3, CalendarClock, CalendarX2, Check, CircleStop, Copy, MessageSquarePlus, MoreHorizontal, Pencil, RefreshCw, Send, SkipForward, Tag, Trash2 } from "lucide-react";
import { useIntl } from "react-intl";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { SharePreviewButton } from "@/components/share/SharePreviewButton";
import { ClientReviewButton } from "@/components/review/ClientReviewButton";
import { reviewLive, reviewStatusLabel } from "@/components/review/clientReviewStatus";
import { AddCommentDialog } from "@/components/post/AddCommentDialog";
import { DeleteFromPlatformDialog } from "@/components/post/DeleteFromPlatformDialog";
import { EditOnPlatformDialog } from "@/components/post/EditOnPlatformDialog";
import { StopWaitingDialog, stopWaitingLabel } from "@/components/post/StopWaitingDialog";
import { platformLabel } from "@/components/post/scheduleRowInsight";
import { networkOffers } from "@/lib/capabilities";
import { networkCapability } from "@/lib/networkLimits";
import { getPlatformDeletions, isEditable, offersComment, type PlatformDelivery, type WaitingDelivery } from "@/services/platformDeletions";
import { deliveryIdOf } from "@/lib/calendarTimelineItems";
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext";
import { rowsOf } from "@/lib/calendarGroups";
import { atHandle, platformCanDeletePublished, platformHasStats, platformName } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { useNetworks } from "@/contexts/NetworksContext";
import { CardLabelsPanel } from "./CardLabelsPanel";
import { CardMenuAccounts, CardPostLinks } from "./CardMenuParts";
import { PostStatsPanel } from "./PostStatsPanel";
import { useDuplicatePost } from "./useDuplicatePost";
import { isApprovedRearm } from "../move/dropTime";
import { PostScheduleDialogs } from "./PostScheduleDialogs";
import { useCardPublishNow } from "./useCardPublishNow";
import { usePostScheduleActions } from "./usePostScheduleActions";
import { useWaitingRows } from "./useWaitingRows";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";
import type { CalendarPostItem } from "@/types/calendar";
import type { PostLabel } from "@/types/postLabel";

const NEVER_BLOCK = () => false;

/** What a card's menu may offer, from the item alone. */
export function cardMenuOptions(item: CalendarPostItem) {
  // A draft or an archived post: no delivery to reschedule, read or delete.
  const unscheduled = !!item.postStatus;
  const published = !unscheduled && item.status === "published";
  const onNetwork = platformHasStats(item.socialConnectionPlatform);
  return {
    canReschedule:
      !unscheduled && ["pending", "reminded", "failed", "cancelled", "skipped"].includes(item.status),
    // Stats read a scheduled delivery's numbers; a "Publish now" card has none
    // there, nor a reminder marked published by hand (no platform id to read).
    canStats: published && onNetwork && !item.platformDeleted && item.delivery !== "direct" && !!item.hasPlatformIds,
    // Only a delivery that recorded a platform id has something to delete: a
    // reminder marked published by hand offered a dialog that could only say
    // "isn't live on any account".
    canDeleteFromPlatform: published && platformCanDeletePublished(item.socialConnectionPlatform) && !item.platformDeleted && !!item.hasPlatformIds,
    // A live post its network may edit (`edit_published`: Facebook); whether this
    // account may is the delivery's own, read when the menu opens.
    mayEditOnPlatform: published && !item.platformDeleted && !!item.hasPlatformIds
      && (networkCapability(item.socialConnectionPlatform, "edit_published") ?? "unsupported") !== "unsupported",
    // A live post, or one part-way out (its next part waits), on a network that takes a comment.
    mayComment: !unscheduled && !item.platformDeleted && networkOffers(item.socialConnectionPlatform, "first_comment")
      && ((published && !!item.hasPlatformIds) || (item.status === "publishing" && !!item.nextPart)),
  };
}

/** Tell every calendar view (and the Drafts page) a post changed: they refetch. */
function announceChange(postId: string) {
  window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId } }));
}

type View = "main" | "labels" | "stats";

/**
 * A post card's actions, one "⋯" away: open, duplicate,
 * reschedule, share preview, tags, Cancel schedule while the post still goes
 * out, and on a published card its stats and delete from the platform. The trigger shows on hover (always on touch), so
 * no new row of buttons sits on the card. Tags and stats open inside the same
 * popover; share is the existing preview button's own popover.
 *
 * "Reschedule…" opens the card's own date-and-time popover where the grid
 * wires one (`onReschedule`); Delete is the card's own (`useCardDelete`).
 *
 * A group card (one post at one time on several accounts, `calendarGroups`)
 * lists its accounts with their own status first, and Stats and Delete from
 * the platform act per account: one row each for the accounts that can.
 *
 * One delivery's own moves sit here too, by name (they left
 * the Day card's row of icons): Publish now…, Retry, Mark as published, Skip
 * reminder — `usePostScheduleActions` and its confirms. A draft's Publish now…,
 * and that of one post queued on several accounts, opens the composer with its
 * accounts under Publish now (`useCardPublishNow`, the peek's too), where the
 * reconnect check runs before anything goes out.
 */
export function CardActionsMenu({
  item,
  onOpen,
  onDuplicate,
  onChanged,
  onLabelsChange,
  onReschedule,
  del,
  onOpenChange: onMenuOpenChange,
  triggerClassName,
}: {
  item: CalendarPostItem;
  onOpen: () => void;
  /** The card's quick date-and-time popover; without it, Reschedule opens the composer. */
  onReschedule?: () => void;
  /** The card's Delete (`useCardDelete`); absent or kind null, no Delete row. An
   *  archived card's `restore` is its Back to Draft row. */
  del?: {
    kind: string | null;
    cancels?: boolean;
    label: string;
    start: (e: MouseEvent) => void;
    restore?: { label: string; start: (e: MouseEvent) => void } | null;
  };
  /** The menu opened or closed (the card's peek stays shut while it is open). */
  onOpenChange?: (open: boolean) => void;
  /** History's opener for the new draft; else the page's. */
  onDuplicate?: (newPostId: string) => void;
  /** The patch names what changed, so the feed repaints the row at once. */
  onChanged?: (patch?: PostFeedPatch) => void;
  /** The post's labels after a change, so the card repaints its chips at once. */
  onLabelsChange: (labels: PostLabel[]) => void;
  triggerClassName?: string;
}) {
  const intl = useIntl();
  // Stats and delete read the network catalog's capabilities: re-render once it lands.
  useNetworks();
  // The app shell always carries the gate; a card mounted alone (a unit
  // test) has none, and nothing to lock.
  const blockWrite = useOptionalCalendarGate()?.blockWrite ?? NEVER_BLOCK;
  const [open, setOpenState] = useState(false);
  const setOpen = (next: boolean) => {
    setOpenState(next);
    onMenuOpenChange?.(next);
  };
  const [view, setView] = useState<View>("main");
  // The account Stats and Delete from the platform act on.
  const [statsFor, setStatsFor] = useState<CalendarPostItem | null>(null);
  const [deleteFor, setDeleteFor] = useState<CalendarPostItem | null>(null);
  // Each live delivery's own state (`GET …/platform-deletions`), read on open only
  // for a card on a network that edits or takes a comment; the one being edited,
  // the ones a comment is written for.
  const [deliveries, setDeliveries] = useState<PlatformDelivery[]>([]);
  const [editing, setEditing] = useState<PlatformDelivery | null>(null);
  const [commenting, setCommenting] = useState<PlatformDelivery[] | null>(null);
  // What of a card going out now still waits, and the delivery being stopped.
  const stopRows = useWaitingRows(item, open);
  const [stopping, setStopping] = useState<WaitingDelivery | null>(null);
  const [labelsDirty, setLabelsDirty] = useState(false);
  // Reschedule… hands the focus to the card's own form: the closing menu must
  // not pull it back to its trigger.
  const [keepFocus, setKeepFocus] = useState(false);
  const { canReschedule } = cardMenuOptions(item);
  const rows = rowsOf(item);
  const group = rows.length > 1;
  const statsRows = rows.filter((r) => cardMenuOptions(r).canStats);
  const deleteRows = rows.filter((r) => cardMenuOptions(r).canDeleteFromPlatform);
  // Only a row that may still edit now: a delivery loaded on an earlier open
  // outlives a Delete from the platform.
  const editRows = rows.flatMap((r) => {
    if (!cardMenuOptions(r).mayEditOnPlatform) return [];
    const delivery = deliveries.find((d) => d.delivery_id === deliveryIdOf(r));
    return delivery && isEditable(delivery) ? [{ r, delivery }] : [];
  });
  // Add a comment…: one row for all of the card's own accounts.
  const mayComment = rows.some((r) => cardMenuOptions(r).mayComment);
  const ownDeliveries = mayComment ? deliveries.filter((d) => rows.some((r) => deliveryIdOf(r) === d.delivery_id)) : [];
  const isDraft = item.postStatus === "draft";
  // A post in the Archive (the Archive filter's card): it opens, duplicates,
  // takes tags, goes Back to Draft or is deleted for good — the List's
  // archived card's moves; never published, scheduled, shared or sent for approval.
  const unscheduled = !!item.postStatus;
  // A group names the account each per-account row acts on.
  const who = (r: CalendarPostItem) => (group ? ` · ${atHandle(r.socialConnectionUsername, r.socialConnectionPlatform, r.socialConnectionDisplayName)}` : "");
  const stop = (e: { stopPropagation: () => void }) => e.stopPropagation();

  const refresh = () => {
    if (onChanged) onChanged();
    else announceChange(item.postId);
  };

  const onOpenChange = (next: boolean) => {
    setOpen(next);
    if (next && (mayComment || rows.some((r) => cardMenuOptions(r).mayEditOnPlatform))) {
      getPlatformDeletions(item.postId).then(setDeliveries, (err: unknown) => {
        setDeliveries([]);
        console.error("Loading a post's deliveries failed", err);
      });
    }
    if (!next) {
      // Each open reads its own: no delivery's state carries over to the next.
      setDeliveries([]);
      setView("main");
      // Tags save one by one; the feed refetches once, when the menu closes.
      if (labelsDirty) {
        setLabelsDirty(false);
        refresh();
      }
    }
  };

  const { busy: duplicating, duplicate } = useDuplicatePost(item, { onDuplicate, refresh, onDone: () => setOpen(false) });
  // One delivery's own moves and their confirms (a group's are its account lines').
  const delivery = usePostScheduleActions({ item, onChanged, onOpen, onDuplicate });
  const { canPublishNow, publishNow: startPublishNow } = useCardPublishNow(item, delivery, onOpen);
  const single = !unscheduled && !group;
  const busy = duplicating || (single && delivery.busy);
  const act = (fn: () => void) => () => {
    setOpen(false);
    if (blockWrite()) return;
    fn();
  };
  // A delivery's Publish now reads the client's approval before its confirm:
  // the card counts its menu open until that flow ends, or a hover peek opened
  // in the read's gap covers the confirm.
  const releaseMenu = useEffectEvent(() => onMenuOpenChange?.(false));
  const publishFlowWas = useRef(false);
  useEffect(() => {
    const was = publishFlowWas.current;
    publishFlowWas.current = delivery.publishFlow;
    if (was && !delivery.publishFlow) releaseMenu();
  }, [delivery.publishFlow]);
  const publishNow = () => {
    setOpenState(false);
    if (!startPublishNow()) onMenuOpenChange?.(false);
  };

  const label = intl.formatMessage({ id: "calendar.card_menu.more", defaultMessage: "Post actions" });
  const row = (
    icon: ReactNode,
    text: string,
    onClick: (e: MouseEvent) => void,
    opts?: { tone?: string; testId?: string; rowId?: string },
  ) => (
    <button
      key={opts?.rowId ?? opts?.testId}
      type="button"
      disabled={busy}
      data-testid={opts?.testId}
      data-row-id={opts?.rowId}
      onClick={onClick}
      className={cn(
        "flex w-full items-center gap-2 px-2 py-1.5 text-left text-sm text-foreground hover:bg-muted disabled:opacity-50 pointer-coarse:min-h-11",
        opts?.tone,
      )}
    >
      {icon}
      <span className="min-w-0 truncate">{text}</span>
    </button>
  );

  return (
    <>
      <Popover open={open} onOpenChange={onOpenChange}>
        <PopoverTrigger asChild>
          <button
            type="button"
            aria-label={label}
            data-testid="card-actions-trigger"
            onClick={stop}
            onKeyDown={stop}
            className={cn(
              "tap-target shrink-0 size-6 rounded-lg border border-line2 bg-background inline-flex items-center justify-center text-foreground/80 transition-all duration-150 hover:border-foreground hover:bg-background-secondary",
              "data-[state=open]:opacity-100",
              triggerClassName,
            )}
          >
            <MoreHorizontal className="size-3" strokeWidth={2.5} />
          </button>
        </PopoverTrigger>
        <PopoverContent
          align="end"
          className={cn("max-h-(--radix-popover-content-available-height) overflow-y-auto p-1.5", view === "main" ? "w-56" : "w-80 max-w-[calc(100vw-1rem)] p-3")}
          data-testid="card-actions-menu"
          // Portaled, yet React bubbles its events to the card: keep a click
          // here from opening the composer behind it.
          onClick={stop}
          onKeyDown={stop}
          onCloseAutoFocus={(e) => {
            if (!keepFocus) return;
            setKeepFocus(false);
            e.preventDefault();
          }}
        >
          {view === "main" && (
            <div className="flex flex-col">
              {group && <CardMenuAccounts rows={rows} />}
              {row(<Pencil className="size-3.5" />, intl.formatMessage({ id: "calendar.card_menu.open", defaultMessage: "Open" }), () => {
                setOpen(false);
                onOpen();
              }, { testId: "card-menu-open" })}
              {canPublishNow &&
                row(
                  <Send className="size-3.5" />,
                  intl.formatMessage({ id: "posts.card.publish_now_menu", defaultMessage: "Publish now…" }),
                  publishNow,
                  { testId: "card-menu-publish-now" },
                )}
              {single && delivery.canRetry &&
                row(
                  <RefreshCw className="size-3.5" />,
                  intl.formatMessage({ id: "calendar.post_actions.retry", defaultMessage: "Retry" }),
                  // Approved in an AI app: the composer shows the copy a retry sends (the server asks first).
                  act(() => (isApprovedRearm(item) ? void delivery.doRetry() : delivery.setRetryOpen(true))),
                  { testId: "card-menu-retry" },
                )}
              {single && delivery.canMarkPublished &&
                row(
                  <Check className="size-3.5" />,
                  intl.formatMessage({ id: "calendar.post_actions.mark_published", defaultMessage: "Mark as published" }),
                  act(() => delivery.setMarkDoneOpen(true)),
                  { testId: "card-menu-mark-published" },
                )}
              {single && delivery.canSkip &&
                row(
                  <SkipForward className="size-3.5" />,
                  intl.formatMessage({ id: "calendar.post_actions.skip_reminder", defaultMessage: "Skip reminder" }),
                  act(() => delivery.setSkipOpen(true)),
                  { testId: "card-menu-skip" },
                )}
              {row(<Copy className="size-3.5" />, intl.formatMessage({ id: "calendar.card_menu.duplicate", defaultMessage: "Duplicate" }), () => { void duplicate(); }, { testId: "card-menu-duplicate" })}
              <CardPostLinks item={item} source="calendar_menu" onDone={() => setOpen(false)} />
              {(canReschedule || isDraft) &&
                row(
                  <CalendarClock className="size-3.5" />,
                  isDraft
                    ? intl.formatMessage({ id: "calendar.card_menu.schedule", defaultMessage: "Schedule" })
                    : onReschedule
                      ? intl.formatMessage({ id: "calendar.card_menu.reschedule_quick", defaultMessage: "Reschedule…" })
                      : intl.formatMessage({ id: "calendar.post_actions.reschedule", defaultMessage: "Reschedule" }),
                  () => {
                    setOpen(false);
                    // A draft is scheduled in the composer; a delivery moves in place.
                    if (!isDraft && onReschedule) {
                      setKeepFocus(true);
                      onReschedule();
                    }
                    else onOpen();
                  },
                  { testId: "card-menu-reschedule" },
                )}
              {/* The existing share button keeps its own popover; the row's
                  label forwards a click on the words to it. An archived post
                  goes out nowhere: nothing to preview. */}
              {item.postStatus !== "archived" && (
                <label className="flex w-full cursor-pointer items-center gap-2 px-2 py-1.5 text-sm text-foreground hover:bg-muted pointer-coarse:min-h-11" data-testid="card-menu-share">
                  <SharePreviewButton postId={item.postId} className="grid size-3.5 shrink-0 place-items-center [&_svg]:size-3.5 [&_svg]:stroke-2" />
                  <span>{intl.formatMessage({ id: "share_preview.button", defaultMessage: "Share preview" })}</span>
                </label>
              )}
              {/* A draft or a post still to go out can go to a client for approval;
                  the row says the status once one was asked. */}
              {(isDraft || (!unscheduled && (item.status === "pending" || item.status === "reminded"))) && (
                <label className="flex w-full cursor-pointer items-center gap-2 px-2 py-1.5 text-sm text-foreground hover:bg-muted pointer-coarse:min-h-11" data-testid="card-menu-review">
                  <ClientReviewButton postId={item.postId} summary={item.clientReview} className="grid size-3.5 shrink-0 place-items-center [&_svg]:size-3.5 [&_svg]:stroke-2" />
                  <span className="min-w-0 truncate">
                    {item.clientReview && reviewLive(item.clientReview.status)
                      ? reviewStatusLabel(intl, item.clientReview.status, item.clientReview.changed_since)
                      : intl.formatMessage({ id: "client_review.owner.button", defaultMessage: "Request approval" })}
                  </span>
                </label>
              )}
              {row(<Tag className="size-3.5" />, intl.formatMessage({ id: "calendar.card_menu.tags", defaultMessage: "Tags" }), () => setView("labels"), { testId: "card-menu-tags" })}
              {statsRows.map((r) =>
                row(
                  <BarChart3 className="size-3.5" />,
                  intl.formatMessage({ id: "calendar.post_stats.title", defaultMessage: "Stats" }) + who(r),
                  () => {
                    setStatsFor(r);
                    setView("stats");
                  },
                  { testId: "card-menu-stats", rowId: `stats-${r.id}` },
                ),
              )}
              {editRows.map(({ r, delivery }) =>
                row(
                  <Pencil className="size-3.5" />,
                  intl.formatMessage(
                    { id: "calendar.post_actions.edit_on_platform", defaultMessage: "Edit on {platform}" },
                    { platform: platformLabel(delivery.platform) },
                  ) + who(r),
                  () => {
                    setOpenState(false);
                    setView("main");
                    setEditing(delivery);
                  },
                  { testId: "card-menu-edit-platform", rowId: `edit-${r.id}` },
                ),
              )}
              {ownDeliveries.some(offersComment) &&
                row(
                  <MessageSquarePlus className="size-3.5" />,
                  intl.formatMessage({ id: "calendar.post_actions.add_comment", defaultMessage: "Add a comment…" }),
                  () => {
                    setView("main");
                    if (blockWrite()) {
                      setOpen(false);
                      return;
                    }
                    setOpenState(false);
                    setCommenting(ownDeliveries);
                  },
                  { testId: "card-menu-add-comment" },
                )}
              {stopRows.map(({ r, delivery }) =>
                row(
                  <CircleStop className="size-3.5" />,
                  stopWaitingLabel(intl, delivery, false) + who(r),
                  () => {
                    setOpenState(false);
                    setView("main");
                    setStopping(delivery);
                  },
                  { testId: "card-menu-stop", rowId: `stop-${r.id}` },
                ),
              )}
              {deleteRows.map((r) =>
                row(
                  <Trash2 className="size-3.5" />,
                  intl.formatMessage(
                    { id: "calendar.post_actions.delete_from_platform", defaultMessage: "Delete from {platform}" },
                    { platform: platformName(r.socialConnectionPlatform, "account") },
                  ) + who(r),
                  () => {
                    // The card keeps counting its menu open while this dialog
                    // is: a hover peek would otherwise open over the dialog.
                    setOpenState(false);
                    setView("main");
                    setDeleteFor(r);
                  },
                  { tone: "text-block-text", testId: "card-menu-delete-platform", rowId: `delete-${r.id}` },
                ),
              )}
              {del?.restore &&
                row(
                  <ArrowLeft className="size-3.5" />,
                  del.restore.label,
                  (e) => {
                    setOpen(false);
                    del.restore?.start(e);
                  },
                  { testId: "card-menu-restore" },
                )}
              {/* Cancel schedule and Move to Drafts are neutral, never a red trash: nothing is deleted. */}
              {del?.kind &&
                row(
                  del.cancels ? (
                    <CalendarX2 className="size-3.5" />
                  ) : del.kind === "drafts" ? (
                    <ArrowLeft className="size-3.5" />
                  ) : del.kind === "archive" ? (
                    // Archive keeps the post (Back to Draft brings it back): never the trash.
                    <Archive className="size-3.5" />
                  ) : (
                    <Trash2 className="size-3.5" />
                  ),
                  del.label,
                  (e) => {
                    setOpen(false);
                    del.start(e);
                  },
                  { tone: del.kind === "remove" || del.kind === "delete" ? "text-block-text" : undefined, testId: "card-menu-delete" },
                )}
            </div>
          )}
          {view === "labels" && (
            <CardLabelsPanel
              postId={item.postId}
              current={item.labels ?? []}
              onBack={() => setView("main")}
              blockWrite={blockWrite}
              onLabelsChange={(labels) => {
                setLabelsDirty(true);
                onLabelsChange(labels);
              }}
            />
          )}
          {view === "stats" && statsFor && (
            <PostStatsPanel scheduledPostId={statsFor.id} connectionId={statsFor.socialConnectionId} onBack={() => setView("main")} />
          )}
        </PopoverContent>
      </Popover>
      {single && (
        <span onClick={stop} className="contents">
          <PostScheduleDialogs controller={delivery} />
        </span>
      )}
      {editing && (
        <span onClick={stop} className="contents">
          <EditOnPlatformDialog
            postId={item.postId}
            delivery={editing}
            onOpenChange={(next) => {
              if (!next) {
                setEditing(null);
                onMenuOpenChange?.(false);
              }
            }}
            onEdited={refresh}
          />
        </span>
      )}
      {commenting && (
        <span onClick={stop} onKeyDown={stop} className="contents">
          <AddCommentDialog
            postId={item.postId}
            deliveries={commenting}
            onOpenChange={(next) => {
              if (!next) {
                setCommenting(null);
                onMenuOpenChange?.(false);
              }
            }}
            onAdded={refresh}
          />
        </span>
      )}
      {stopping && (
        <span onClick={stop} onKeyDown={stop} className="contents">
          <StopWaitingDialog
            postId={item.postId}
            delivery={stopping}
            onOpenChange={(next) => {
              if (!next) {
                setStopping(null);
                onMenuOpenChange?.(false);
              }
            }}
            onStopped={refresh}
          />
        </span>
      )}
      {deleteFor && (
        <span onClick={stop} className="contents">
          <DeleteFromPlatformDialog
            postId={deleteFor.postId}
            deliveryId={deliveryIdOf(deleteFor)}
            open
            onOpenChange={(next) => {
              if (!next) {
                setDeleteFor(null);
                onMenuOpenChange?.(false);
              }
            }}
            onDeleted={refresh}
          />
        </span>
      )}
    </>
  );
}
