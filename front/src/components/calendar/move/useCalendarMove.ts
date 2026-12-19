"use client";
import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext";
import { useCalendarGate } from "@/contexts/CalendarGateContext";
import { apiErrorText } from "@/lib/apiErrorText";
import { ApiError, isLimitError } from "@/services/api";
import { updatePost } from "@/services/posts";
import { updateDeliveryPlan, updateScheduledPost } from "@/services/scheduled-posts";
import type { CalendarPostItem } from "@/types/calendar";
import { applyMove, planMove, restoreRows, type MovePlan } from "./dropTime";
import { moveLabel } from "./moveLabel";
import { createSavingStore } from "./moveStore";
import { isNoLongerDraft, sayNoLongerDraft } from "./stillDraft";

/** How long "Moved to … · Undo" stays up. */
export const UNDO_MS = 6000;
/** One Undo toast at a time: a newer move's replaces the older one (its button with it). */
export const UNDO_TOAST_ID = "calendar-move-undo";

type Times = { id: string; at: string }[];
/** What the calendar read: each row's time and status, or a draft's date. */
type Seen = { id: string; at: string; status: CalendarPostItem["status"] }[] | string;

/**
 * One write for the whole move: a draft's date, one row, or a group's rows in
 * one plan. Rows always keep their AI-app approved copy (a time-only gesture
 * never releases it: 409 `approved_copy_review`). `seen` is what the calendar
 * read — each row's status and time, a draft's date — checked by the server
 * under its locks: one that no longer holds refuses the whole write (409
 * `delivery_changed`, `post_changed`), so a row cancelled in another tab is
 * never re-armed by a drag.
 */
export async function sendTimes(
  plan: Pick<MovePlan, "kind" | "postId">,
  times: Times,
  seen: Seen,
  /** The Studio Plan's card: the rows are the post's whole group at its time, or the server refuses. */
  wholeGroup = false,
): Promise<void> {
  if (plan.kind === "draft") {
    // Only while it is still a draft at the date it was read: a stale card never
    // moves a scheduled post, nor undoes another tab's move.
    await updatePost(plan.postId, {
      eventDate: times[0].at,
      expectStatus: "draft",
      ...(typeof seen === "string" ? { expectEventDate: seen } : {}),
    });
    return;
  }
  const byId = new Map(typeof seen === "string" ? [] : seen.map((s) => [s.id, s]));
  const expect = (id: string) => {
    const s = byId.get(id);
    return s ? { expectStatus: s.status, expectScheduledAt: s.at } : {};
  };
  if (wholeGroup || times.length > 1) {
    await updateDeliveryPlan(plan.postId, {
      create: [],
      update: times.map((t) => ({ scheduledPostId: t.id, scheduledAt: t.at, ...expect(t.id) })),
      removeIds: [],
      keepApprovedCopy: true,
      ...(wholeGroup ? { expectWholeGroup: true } : {}),
    });
  } else {
    await updateScheduledPost(times[0].id, { scheduledAt: times[0].at, keepApprovedCopy: true, ...expect(times[0].id) });
  }
}

/** The server says the row or post changed since the calendar read it. */
export const isChanged = (err: unknown) =>
  err instanceof ApiError && (err.code === "delivery_changed" || err.code === "post_changed");

/** "The post changed": the caller reads the calendar again. */
export function sayChanged(intl: IntlShape) {
  toast(
    intl.formatMessage({
      id: "calendar.move.changed",
      defaultMessage: "This post changed in the meantime — the calendar is up to date now",
    }),
  );
}

/** Re-timing would release copy approved in an AI app: the composer reviews it first. */
export const isApprovedCopyReview = (err: unknown) => err instanceof ApiError && err.code === "approved_copy_review";

/** The Drafts page and History recount when a delivery moved (a re-armed failure too). */
function announce(postId: string) {
  window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId } }));
}

/**
 * Moving a card to a new time — the one path a drag, the keyboard and
 * "Reschedule…" share. The card jumps at once; a refused write puts it back,
 * says the server's reason (a plan limit opens the upgrade dialog instead) and
 * reads the window again, and a move of pending rows or a draft offers Undo
 * for six seconds. One write per row at a time: while a row's move or Undo is
 * on its way the row does not move again (`saving`), so a move never builds
 * on a time the server has not taken. Each write tells the host to drop reads
 * that started before it (`invalidateReads`).
 */
export function useCalendarMove({
  items,
  setItems,
  reloadTimeline,
  invalidateReads,
  onReview,
}: {
  items: CalendarPostItem[];
  setItems: Dispatch<SetStateAction<CalendarPostItem[]>>;
  reloadTimeline: () => void;
  /** A read already under way would paint the feed as it was before this write. */
  invalidateReads?: () => void;
  /** Opens the post in the composer, where its approved copy is reviewed. */
  onReview?: (item: CalendarPostItem) => void;
}) {
  const intl = useIntl();
  const { blockWrite, blockDraft } = useCalendarGate();
  const itemsRef = useRef(items);
  useEffect(() => {
    itemsRef.current = items;
  }, [items]);
  const [saving] = useState(createSavingStore);

  /** Run one write of these rows, or nothing while another of theirs is on its way. */
  const exclusive = useCallback(
    async <T,>(ids: string[], run: () => Promise<T>): Promise<T | "busy"> => {
      if (saving.has(ids)) return "busy";
      saving.add(ids);
      try {
        return await run();
      } finally {
        saving.remove(ids);
      }
    },
    [saving],
  );

  const refused = useCallback(
    (err: unknown, item?: CalendarPostItem) => {
      if (isLimitError(err)) return;
      if (isApprovedCopyReview(err)) {
        toast(
          intl.formatMessage({
            id: "calendar.move.review_approved_copy",
            defaultMessage: "Open the post to review the copy before retrying",
          }),
        );
        if (item) onReview?.(item);
        return;
      }
      toast.error(intl.formatMessage({ id: "calendar.page.couldnt_move_post", defaultMessage: "Couldn't reschedule post" }), {
        description: apiErrorText(err, intl),
      });
    },
    [intl, onReview],
  );

  const undo = useCallback(
    async (plan: MovePlan, previous: Times) => {
      toast.dismiss(UNDO_TOAST_ID);
      const changed = () =>
        toast(intl.formatMessage({ id: "calendar.move.undo_changed", defaultMessage: "Couldn't undo — the post changed" }));
      const moved = itemsRef.current.filter((it) => plan.ids.includes(it.id));
      const outcome = await exclusive(plan.ids, async () => {
        invalidateReads?.();
        try {
          if (plan.kind !== "draft") {
            const byId = new Map(previous.map((t) => [t.id, new Date(t.at)]));
            setItems((curr) =>
              curr.map((it) => {
                const at = byId.get(it.id);
                return at ? applyMove([it], [it.id], at)[0] : it;
              }),
            );
          }
          // One conditional write: every row back, or none of them — each still
          // pending at the moved-to time, a draft still at the moved-to date.
          await sendTimes(
            plan,
            previous,
            plan.kind === "draft" ? plan.to : plan.ids.map((id) => ({ id, at: plan.to, status: "pending" as const })),
          );
          return "ok";
        } catch (err) {
          return isChanged(err) || isNoLongerDraft(err) ? "changed" : err;
        }
      });
      if (outcome === "ok") announce(plan.postId);
      else {
        setItems((curr) => restoreRows(curr, moved));
        if (outcome === "changed" || outcome === "busy") changed();
        else refused(outcome);
      }
      reloadTimeline();
    },
    [exclusive, invalidateReads, intl, setItems, refused, reloadTimeline],
  );

  /** Move `item` to `at`. Resolves true when the server took it. */
  const move = useCallback(
    async (item: CalendarPostItem, at: Date): Promise<boolean> => {
      const plan = planMove(item, at);
      // A draft's day is a draft's edit, view mode's too; a queued post's time is not.
      if (plan?.kind === "draft" ? blockDraft() : blockWrite()) return false;
      if (!plan || saving.has(plan.ids)) return false;
      const before = itemsRef.current.filter((it) => plan.ids.includes(it.id));
      const outcome = await exclusive(plan.ids, async (): Promise<"ok" | "stale" | "changed" | unknown> => {
        invalidateReads?.();
        setItems((curr) => applyMove(curr, plan.ids, at));
        try {
          await sendTimes(
            plan,
            plan.ids.map((id) => ({ id, at: plan.to })),
            plan.from,
          );
          return "ok";
        } catch (err) {
          // A draft card gone stale (scheduled meanwhile), or a row or draft
          // another tab changed since the calendar read it: the server refused.
          if (isNoLongerDraft(err)) return "stale";
          return isChanged(err) ? "changed" : (err ?? "error");
        }
      });
      if (outcome === "busy") return false;
      if (outcome !== "ok") {
        setItems((curr) => restoreRows(curr, before));
        if (outcome === "stale") sayNoLongerDraft(intl);
        else if (outcome === "changed") sayChanged(intl);
        else refused(outcome, item);
        // What the server holds now (the row may have just published).
        reloadTimeline();
        return false;
      }
      announce(plan.postId);
      reloadTimeline();
      const previous: Times = plan.kind === "draft" ? [{ id: plan.ids[0], at: plan.from }] : plan.from;
      // Undo is a time-only write: offered for pending rows and drafts alone
      // (a re-armed row would stay armed at a time the user had cancelled),
      // and never back to a time that has gone by (a draft's date can).
      const canUndo =
        plan.undoable && (plan.kind === "draft" || previous.every((t) => new Date(t.at).getTime() > Date.now()));
      toast.success(
        intl.formatMessage({ id: "calendar.move.moved", defaultMessage: "Moved to {when}" }, { when: moveLabel(at, intl) }),
        {
          id: UNDO_TOAST_ID,
          duration: UNDO_MS,
          ...(canUndo
            ? {
                action: {
                  label: intl.formatMessage({ id: "calendar.move.undo", defaultMessage: "Undo" }),
                  onClick: () => void undo(plan, previous),
                },
              }
            : { action: undefined }),
        },
      );
      return true;
    },
    [blockWrite, blockDraft, saving, exclusive, invalidateReads, setItems, intl, refused, reloadTimeline, undo],
  );

  return { move, saving };
}
