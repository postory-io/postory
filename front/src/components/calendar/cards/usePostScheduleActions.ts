"use client";

import { useEffect, useState, type MouseEvent } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { cancelDelivery, deleteScheduledPost, publishNow, updateScheduledPost } from "@/services/scheduled-posts";
import { usePublicationPrice } from "@/components/post/useXLinkPriceAcknowledgement";
import { effectivePartsFor } from "@/components/post/scheduleRowInsight";
import { publicationCost } from "@/lib/publicationCost";
import type { Post } from "@/types/post";
import { duplicatePost, getPost } from "@/services/posts";
import { isLimitError } from "@/services/api";
import { PUBLISH_BATCH_FINISHED_EVENT, usePublishTask } from "@/components/post/publishing/publishingContext";
import { deliveryIdOf } from "@/lib/calendarTimelineItems";
import { apiErrorText } from "@/lib/apiErrorText";
import { atHandle, platformName } from "@/lib/platformNames";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { rowsOf } from "@/lib/calendarGroups";
import { useClientReviewConfirm } from "@/components/review/useClientReviewConfirm";
import { useCancelSchedule } from "./useCancelSchedule";
import { postScheduleEligibility, type PostScheduleActionsProps } from "./postScheduleEligibility";
import { isApprovedCopyReview, isChanged, sayChanged } from "../move/useCalendarMove";

/**
 * Tell the rest of the app a post's deliveries moved. The Drafts page badge and
 * its Scheduled list both listen for this, so a retry / publish-now / move done
 * on the calendar does not leave a stale red count behind on a page that is
 * already open.
 */
function announceDeliveryChange(postId: string) {
  window.dispatchEvent(
    new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId } }),
  );
}

const NEVER_BLOCK = () => false;

/** Rows that keep the post out of Drafts after a cancel (the server's `_has_active_or_published`; a superseded row is a failed one there). */
const KEEPS_POST = new Set(["pending", "reminded", "publishing", "failed", "published", "superseded"]);

export function usePostScheduleActions({ item, onChanged, onDuplicate, onReschedule, onOpen, postRows }: PostScheduleActionsProps) {
  // Read-only gate: on a locked plan, clicking any action opens the upgrade
  // dialog instead of mutating / showing a confirm prompt.
  const intl = useIntl();
  // The app shell always carries the gate; a card mounted alone (a unit test)
  // has none, and nothing to lock.
  const gate = useOptionalCalendarGate();
  const blockWrite = gate?.blockWrite ?? NEVER_BLOCK;
  const blockDraft = gate?.blockDraft ?? NEVER_BLOCK;
  const { dispatchBatch } = usePublishTask();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [publishOpen, setPublishOpen] = useState(false);
  const publishPricing = usePublicationPrice(publishOpen);
  const [pricePost, setPricePost] = useState<Post | null>(null);
  const [pricePostFailed, setPricePostFailed] = useState(false);
  const [priceRead, setPriceRead] = useState(0);
  useEffect(() => {
    if (!publishOpen) return;
    let live = true;
    getPost(item.postId).then((post) => { if (live) setPricePost(post); })
      .catch(() => { if (live) setPricePostFailed(true); });
    return () => { live = false; };
  }, [publishOpen, item.postId, priceRead]);
  // Publish now intentionally adopts current pricing; legacy automatic prices
  // in publicationPrices describe waiting for the scheduled delivery instead.
  const publishPrice = publishPricing.price && pricePost
    ? publicationCost(publishPricing.price, [{
        platform: item.socialConnectionPlatform,
        parts: effectivePartsFor(pricePost, item.socialConnectionId, item.socialConnectionPlatform),
        isReply: !!pricePost.replyTo,
      }])
    : null;
  const publishPriceFailed = publishPricing.failed || pricePostFailed;
  const retryPublishPrice = () => { setPricePost(null); setPricePostFailed(false); publishPricing.retry(); setPriceRead((value) => value + 1); };
  // A post sent to a client for approval asks once before its Publish now
  // confirm, as the composer and the posts list do: the
  // request is read fresh, the card's copy of the post may predate it.
  const reviewConfirm = useClientReviewConfirm(item.postId, item.clientReview);
  const openPublish = () => void reviewConfirm.guard(() => { setPricePost(null); setPricePostFailed(false); setPublishOpen(true); })();
  const [skipOpen, setSkipOpen] = useState(false);
  const [markDoneOpen, setMarkDoneOpen] = useState(false);
  const [removeOpen, setRemoveOpen] = useState(false);
  const [retryOpen, setRetryOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  // "Cancel schedule" (or Move to Drafts, when nothing goes out) is post-wide:
  // every delivery of the post, read before the confirm.
  const unschedule = useCancelSchedule({
    postId: item.postId,
    onDone: () => {
      // Post-wide: every card of this post leaves the scheduled feed, not just
      // the one that was clicked.
      onChanged?.({ id: item.id, postId: item.postId, removed: true });
      announceDeliveryChange(item.postId);
    },
    onStale: () => onChanged?.(),
  });

  const eligibility = postScheduleEligibility({ item, onDuplicate, onReschedule });
  const { holdsPublishedParts } = eligibility;
  // This delivery is the post's last one going out: its Cancel moves the post to
  // Drafts (`cancelDelivery`). Read from the card's rows; the toast says what
  // the server actually did.
  const lastLive = !(postRows ?? rowsOf(item)).some((row) =>
    row.id !== item.id && row.delivery !== "direct" && KEEPS_POST.has(row.status));
  const stop = (e: MouseEvent) => e.stopPropagation();

  const doPublish = async () => {
    if (busy) return;
    setBusy(true);
    try {
      // Never sends a draft edited since an AI app's approval in its place: the
      // server refuses (approved_copy_review) and the composer opens to review it.
      await publishNow(item.id, { keepApprovedCopy: true });
      // Accepted, not out yet: the send can still fail, and the card shows its outcome (as the composer's toast).
      const handle = atHandle(item.socialConnectionUsername, item.socialConnectionPlatform, item.socialConnectionDisplayName);
      toast.success(handle
        ? intl.formatMessage({ id: "composer.toast.publishing_to", defaultMessage: "Publishing to {handle}…" }, { handle })
        : intl.formatMessage({ id: "composer.toast.publishing", defaultMessage: "Publishing…" }));
      onChanged?.({ id: item.id, status: "publishing" });
      announceDeliveryChange(item.postId);
      setPublishOpen(false);
    } catch (e) {
      if (isApprovedCopyReview(e)) {
        setPublishOpen(false);
        toast(
          intl.formatMessage({
            id: "calendar.post_actions.review_approved_copy_publish",
            defaultMessage: "Open the post to review the copy before publishing",
          }),
        );
        onOpen?.();
        return;
      }
      // A plan-limit 429 already triggered the global upgrade dialog — don't
      // also dump the raw API error into a toast.
      if (!isLimitError(e)) {
        // The API's own detail ("Reconnect @user before publishing"), not the
        // "POST … → 409:" wrapper — this is a dispatch path like the others.
        toast.error(intl.formatMessage({ id: "calendar.post_actions.publish_failed", defaultMessage: "Couldn't publish post" }), {
          description: apiErrorText(e, intl),
        });
      }
    } finally {
      setBusy(false);
    }
  };

  const doCancel = async () => {
    if (busy) return;
    setBusy(true);
    try {
      // One delivery's Cancel, the composer row's own path (`cancelDelivery`):
      // back to Drafts once nothing else of the post is queued or out, an AI
      // app's approved row too. Other channels stay scheduled.
      const cancellation = await cancelDelivery(item.id, item.postId);
      const network = platformName(item.socialConnectionPlatform, intl.formatMessage({ id: "schedule_section.account_fallback", defaultMessage: "Channel" }));
      // A post back in Drafts has no rows left: the server dropped them.
      const toDrafts = cancellation.rowsLeft?.length === 0;
      if (cancellation.outcome === "requested") {
        toast.warning(intl.formatMessage({ id: "calendar.post_actions.cancel_requested", defaultMessage: "Cancellation requested" }), {
          description: intl.formatMessage({
            id: "calendar.post_actions.cancel_requested_desc",
            defaultMessage: "Publishing started before the cancellation completed, so the post may still go live.",
          }),
        });
      } else {
        toast.success(
          holdsPublishedParts
            ? intl.formatMessage({ id: "calendar.post_actions.stopped_live_parts_stay", defaultMessage: "Stopped — the live parts stay up" })
            : toDrafts
              ? intl.formatMessage({ id: "calendar.post_actions.cancelled_on_to_drafts", defaultMessage: "Cancelled on {network} — moved to Drafts" }, { network })
              : intl.formatMessage({ id: "calendar.post_actions.cancelled_on", defaultMessage: "Cancelled on {network}" }, { network }),
        );
      }
      onChanged?.(toDrafts
        ? { id: item.id, postId: item.postId, removed: true }
        : { id: item.id, status: cancellation.scheduledPost.status });
      // The post may have left Scheduled: the Drafts page's badge and lists
      // listen for this, as they do for a retry or a move.
      announceDeliveryChange(item.postId);
      setConfirmOpen(false);
    } catch (e) {
      toast.error(intl.formatMessage({ id: "calendar.post_actions.cancel_failed", defaultMessage: "Couldn't cancel schedule" }), {
        description: apiErrorText(e, intl),
      });
    } finally {
      setBusy(false);
    }
  };

  const doSkip = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await updateScheduledPost(item.id, { status: "skipped" });
      toast.success(intl.formatMessage({ id: "calendar.post_actions.reminder_skipped", defaultMessage: "Reminder skipped" }));
      onChanged?.({ id: item.id, status: "skipped" });
      setSkipOpen(false);
    } catch (e) {
      toast.error(intl.formatMessage({ id: "calendar.post_actions.skip_failed", defaultMessage: "Couldn't skip reminder" }), {
        description: apiErrorText(e, intl),
      });
    } finally {
      setBusy(false);
    }
  };

  const doMarkPublished = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await updateScheduledPost(item.id, { status: "published" });
      toast.success(intl.formatMessage({ id: "calendar.post_actions.marked_published", defaultMessage: "Marked as published" }));
      onChanged?.({ id: item.id, status: "published" });
      setMarkDoneOpen(false);
    } catch (e) {
      toast.error(intl.formatMessage({ id: "calendar.post_actions.mark_published_failed", defaultMessage: "Couldn't mark as published" }), {
        description: apiErrorText(e, intl),
      });
    } finally {
      setBusy(false);
    }
  };

  const doRemove = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await deleteScheduledPost(item.id);
      toast.success(intl.formatMessage({ id: "calendar.post_actions.post_removed", defaultMessage: "Post removed" }));
      onChanged?.({ id: item.id, removed: true });
      setRemoveOpen(false);
    } catch (err) {
      toast.error(intl.formatMessage({ id: "calendar.post_actions.remove_failed", defaultMessage: "Couldn't remove post" }), {
        description: apiErrorText(err, intl),
      });
    } finally {
      setBusy(false);
    }
  };

  const doRetry = async () => {
    if (busy) return;
    setBusy(true);
    if (item.delivery === "direct") {
      // A failed Publish now: retried as one, on that delivery (the failures dialog's Retry).
      try {
        const accepted = await dispatchBatch(item.postId, [item.socialConnectionId], undefined, [deliveryIdOf(item)]);
        if (accepted) {
          onChanged?.({ id: item.id, removed: true });
          setRetryOpen(false);
        }
      } finally {
        setBusy(false);
      }
      return;
    }
    try {
      // Re-queue ~1 min out: this resets a failed row to pending (server clears
      // last_error + retry_count), so the scheduler picks it up on its next tick.
      const when = new Date(Date.now() + 60_000).toISOString();
      // Never releases copy approved in an AI app: the server refuses
      // (approved_copy_review) and the composer opens to review it.
      // Only while the row is still the failure the dialog showed: one cancelled
      // or retried in another tab is never re-armed (409 delivery_changed).
      await updateScheduledPost(item.id, {
        scheduledAt: when,
        keepApprovedCopy: true,
        expectStatus: item.status,
        expectScheduledAt: item.scheduledAt,
      });
      toast.success(intl.formatMessage({ id: "calendar.post_actions.retrying", defaultMessage: "Retrying — re-queued to publish shortly" }));
      onChanged?.({ id: item.id, status: "pending" });
      // The Drafts page badge counts failed/pending rows; if it is open behind
      // the calendar it must not keep showing the failure we just re-armed.
      announceDeliveryChange(item.postId);
      setRetryOpen(false);
    } catch (err) {
      if (isChanged(err)) {
        setRetryOpen(false);
        sayChanged(intl);
        onChanged?.();
        return;
      }
      if (isApprovedCopyReview(err)) {
        setRetryOpen(false);
        toast(
          intl.formatMessage({
            id: "calendar.move.review_approved_copy",
            defaultMessage: "Open the post to review the copy before retrying",
          }),
        );
        onOpen?.();
        return;
      }
      toast.error(intl.formatMessage({ id: "calendar.post_actions.retry_failed", defaultMessage: "Couldn't retry post" }), {
        description: apiErrorText(err, intl),
      });
    } finally {
      setBusy(false);
    }
  };

  /** Cancel the post's schedule (or move it to Drafts): `useCancelSchedule`. */
  const openMoveToDrafts = async (e: MouseEvent) => {
    stop(e);
    if (blockDraft()) return;
    if (busy) return;
    await unschedule.start();
  };

  const openReschedule = (e: MouseEvent) => {
    stop(e);
    if (busy) return;
    onReschedule?.();
  };

  const doDuplicate = async (e: MouseEvent) => {
    stop(e);
    if (blockDraft()) return;
    if (busy || !onDuplicate) return;
    setBusy(true);
    try {
      const draft = await duplicatePost(item.postId);
      toast.success(intl.formatMessage({ id: "calendar.post_actions.duplicated", defaultMessage: "Duplicated to a new draft" }));
      onDuplicate(draft.id);
    } catch (err) {
      toast.error(intl.formatMessage({ id: "calendar.post_actions.duplicate_failed", defaultMessage: "Couldn't duplicate post" }), {
        description: apiErrorText(err, intl),
      });
    } finally {
      setBusy(false);
    }
  };

  return { ...eligibility, item, blockWrite, blockDraft, confirmOpen, setConfirmOpen, publishOpen, setPublishOpen,
    publishPrice, publishPriceFailed, retryPublishPrice,
    openPublish, reviewConfirmDialog: reviewConfirm.dialog,
    // Publish now's flow is on: the approval read, its confirm or "Publish now?".
    publishFlow: reviewConfirm.active || publishOpen,
    skipOpen, setSkipOpen, markDoneOpen, setMarkDoneOpen, removeOpen, setRemoveOpen,
    retryOpen, setRetryOpen, busy: busy || unschedule.busy, unschedule, lastLive, stop, doPublish,
    doCancel, doSkip, doMarkPublished, doRemove, doRetry,
    openMoveToDrafts, openReschedule, doDuplicate };
}
