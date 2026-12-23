"use client";
import { useState, type MouseEvent, type ReactNode } from "react";
import { useIntl } from "react-intl";
import analytics from "@/lib/analytics";
import { toast } from "sonner";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { apiErrorText } from "@/lib/apiErrorText";
import { rowsOf } from "@/lib/calendarGroups";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext";
import { DeletePostWarning } from "@/components/post/PostDestructiveWarnings";
import { deleteDropsRowCount } from "@/components/post/deleteDropsRowCount";
import { deletePost, updatePostStatus } from "@/services/posts";
import { listPostRows } from "@/services/scheduled-posts";
import { isNoLongerDraft, sayNoLongerDraft } from "../move/stillDraft";
import type { CalendarPostItem } from "@/types/calendar";
import type { ScheduledPost } from "@/types/scheduled-post";
import { postScheduleEligibility } from "./postScheduleEligibility";
import { PostScheduleDialogs } from "./PostScheduleDialogs";
import { usePostScheduleActions } from "./usePostScheduleActions";

const NEVER_BLOCK = () => false;
const UNSENT = new Set(["pending", "reminded", "failed", "cancelled", "skipped"]);
const GOING = new Set(["pending", "reminded"]);

/**
 * How a card's "Delete" takes the post off the calendar — the same act and
 * confirm the card's own buttons use, so the menu and the peek never promise
 * something else:
 * - a draft goes to Archive (the Drafts tab's trash; no delivery could fire);
 * - a post in the Archive is deleted for good, after the List's own confirm and
 *   by its guard (`deletePost` `undeliveredOnly`: refused for a post no longer
 *   archived or one whose delete would drop a delivery that went out); its
 *   other move is Back to Draft (`restore`);
 * - one settled delivery (failed, cancelled, skipped) is removed for good, after "Remove this post?";
 * - anything still going out is "Cancel schedule": every pending delivery of
 *   the post stops and it returns to Drafts, after the confirm that names the
 *   channels it stops and where the post lands (`useCancelSchedule`); a group
 *   of settled rows only (nothing going out) reads "Move to Drafts".
 * A published or publishing card has no Delete here: "Delete from …" is its act.
 */
export type CardDeleteKind = "archive" | "remove" | "drafts" | "delete";

export function cardDeleteKind(item: CalendarPostItem): CardDeleteKind | null {
  if (item.postStatus === "archived") return "delete";
  if (item.postStatus) return "archive";
  const rows = rowsOf(item).filter((r) => r.delivery !== "direct");
  if (rows.length === 1 && postScheduleEligibility({ item: rows[0] }).canRemove) return "remove";
  return rows.some((r) => UNSENT.has(r.status)) ? "drafts" : null;
}

export function useCardDelete(item: CalendarPostItem, onChanged?: (patch?: PostFeedPatch) => void, onOpen?: () => void) {
  const intl = useIntl();
  const blockDraft = useOptionalCalendarGate()?.blockDraft ?? NEVER_BLOCK;
  const controller = usePostScheduleActions({ item, onChanged, onOpen });
  const [busy, setBusy] = useState(false);
  const kind = cardDeleteKind(item);
  // Something still goes out: the act is "Cancel schedule", not a tidy-up.
  const cancels = kind === "drafts" && rowsOf(item).some((r) => r.delivery !== "direct" && GOING.has(r.status));

  const label =
    kind === "delete"
      ? intl.formatMessage({ id: "posts.card.delete_permanently", defaultMessage: "Delete permanently" })
      : kind === "archive"
      ? intl.formatMessage({ id: "posts.card.move_to_archive", defaultMessage: "Move to Archive" })
      : kind === "remove"
        ? intl.formatMessage({ id: "calendar.post_actions.remove_post", defaultMessage: "Remove post" })
        : cancels
          ? intl.formatMessage({ id: "calendar.post_actions.cancel_schedule", defaultMessage: "Cancel schedule" })
          : intl.formatMessage({ id: "calendar.post_actions.move_to_drafts", defaultMessage: "Move to Drafts" });

  // Without a host (a card in a list), the page recounts on the event Duplicate sends too.
  const changed = (patch?: PostFeedPatch) => {
    if (onChanged) onChanged(patch);
    else window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId: item.postId } }));
  };

  const archive = async () => {
    if (busy) return;
    setBusy(true);
    try {
      // A stale draft card (scheduled elsewhere meanwhile): archiving would
      // cancel its live schedules. Only a post still a draft goes to Archive.
      await updatePostStatus(item.postId, "archived", "draft");
      analytics.capture("post_status_changed", {
        from_status: "draft",
        to_status: "archived",
        platform: item.socialConnectionPlatform ?? undefined,
      });
      toast.success(intl.formatMessage({ id: "composer.toast.moved_to_archive", defaultMessage: "Post moved to archive" }));
      changed({ id: item.id, removed: true });
    } catch (e) {
      if (isNoLongerDraft(e)) sayNoLongerDraft(intl);
      else
        toast.error(intl.formatMessage({ id: "posts.card.archive_failed", defaultMessage: "Couldn’t archive" }), {
          description: apiErrorText(e, intl),
        });
      changed();
    } finally {
      setBusy(false);
    }
  };

  // The archived card's Delete permanently: the confirm names the delivery
  // records it drops, read as it opens (the List's count, its rows).
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteRows, setDeleteRows] = useState<ScheduledPost[] | null>(null);
  const openDelete = () => {
    setDeleteRows(null);
    setDeleteOpen(true);
    listPostRows(item.postId).then(setDeleteRows, () => setDeleteRows([]));
  };
  const deletePermanently = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await deletePost(item.postId, { undeliveredOnly: true });
      changed({ id: item.id, removed: true });
    } catch (e) {
      // Restored, rescheduled or gone out meanwhile: the server's reason, and a fresh read.
      toast.error(intl.formatMessage({ id: "posts.card.delete_failed", defaultMessage: "Couldn’t delete" }), {
        description: apiErrorText(e, intl),
      });
      changed();
    } finally {
      setBusy(false);
      setDeleteOpen(false);
    }
  };

  // Back to Draft, only while the post is still archived (`expectStatus`).
  const restore = async (e: MouseEvent) => {
    e.stopPropagation();
    if (busy || blockDraft()) return;
    setBusy(true);
    try {
      await updatePostStatus(item.postId, "draft", "archived");
      analytics.capture("post_status_changed", {
        from_status: "archived",
        to_status: "draft",
        platform: item.socialConnectionPlatform ?? undefined,
      });
      changed({ id: item.id, removed: true });
    } catch (err) {
      if (isNoLongerDraft(err)) {
        toast(
          intl.formatMessage({
            id: "calendar.archived.changed",
            defaultMessage: "This post is no longer in the Archive — the calendar is up to date now",
          }),
        );
      } else {
        toast.error(intl.formatMessage({ id: "posts.card.restore_failed", defaultMessage: "Couldn’t restore" }), {
          description: apiErrorText(err, intl),
        });
      }
      changed();
    } finally {
      setBusy(false);
    }
  };

  const start = (e: MouseEvent) => {
    e.stopPropagation();
    if (!kind || blockDraft()) return;
    if (kind === "delete") openDelete();
    else if (kind === "archive") void archive();
    else if (kind === "remove") controller.setRemoveOpen(true);
    else void controller.openMoveToDrafts(e);
  };

  let dialogs: ReactNode = null;
  if (kind === "delete") {
    dialogs = (
      // Portaled, yet React bubbles its clicks to the cell around the card.
      <span className="contents" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
        <DeletePostWarning
          open={deleteOpen}
          onOpenChange={setDeleteOpen}
          attachedRowCount={deleteDropsRowCount({ publishedAt: undefined }, deleteRows ?? [])}
          onConfirm={() => void deletePermanently()}
          isLoading={busy || deleteRows === null}
        />
      </span>
    );
  } else if (kind && kind !== "archive") {
    dialogs = (
      <span className="contents" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
        <PostScheduleDialogs controller={controller} />
      </span>
    );
  }

  return {
    kind,
    /** Stops a schedule ("Cancel schedule"), not only tidies settled rows. */
    cancels,
    label,
    busy: busy || controller.busy,
    start,
    /** An archived card's Back to Draft; null on every other card. */
    restore:
      kind === "delete"
        ? { label: intl.formatMessage({ id: "posts.card.back_to_draft", defaultMessage: "Back to Draft" }), start: restore }
        : null,
    dialogs,
    /** The delivery's own moves, whose confirms `dialogs` draws: the peek's Publish now runs on them. */
    delivery: controller,
  };
}
