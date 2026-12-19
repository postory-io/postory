"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import analytics from "@/lib/analytics";
import { useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";

import { isApprovedCopyReview, isChanged, sendTimes, UNDO_MS, UNDO_TOAST_ID } from "@/components/calendar/move/useCalendarMove";
import { moveBlockText } from "@/components/calendar/move/moveLabel";
import { isNoLongerDraft } from "@/components/calendar/move/stillDraft";
import { failedActionText } from "@/lib/apiErrorText";
import { isLimitError } from "@/services/api";
import { getAccountSlots } from "@/services/accountSlots";
import type { SessionPlan } from "@/services/studioPlan";

import { freeAccountsAt, planMoveBlock, type PlanMoveBlock, type PlanPostEntry, type PlanSlotEntry } from "./planItems";
import { formatSlotTime } from "./placementText";

/** A minute: an outside channel's slots are read at the drop's own time alone. */
const MINUTE_MS = 60_000;

/** The server holds something else than the plan read. */
const stale = (err: unknown) => isChanged(err) || isNoLongerDraft(err);

/** Why a card does not move, in its toast's words. */
function blockText(block: PlanMoveBlock, intl: IntlShape): string {
  if (block === "posted") return moveBlockText("published", intl);
  if (block === "reminded") return moveBlockText("reminded", intl);
  if (block === "failed") {
    return intl.formatMessage({ id: "studio.plan.move_failed_post", defaultMessage: "This post failed. Open it to pick a new time." });
  }
  if (block === "mixed") {
    return intl.formatMessage({
      id: "studio.plan.move_mixed",
      defaultMessage: "A post moves on all its channels at once, and one of these is no longer queued. Open it to change a time.",
    });
  }
  return intl.formatMessage({ id: "studio.plan.move_unknown", defaultMessage: "Couldn't check all of this post's channels. Try again." });
}

export interface PlanMoveOptions {
  plan: SessionPlan | null;
  /** A locked calendar: opens the upgrade dialog and answers true. */
  blockWrite: () => boolean;
  /** The plan read again. */
  reload: () => void;
  /** A write landed: the chat's posts may show it. */
  onChanged?: () => void;
  /** The post in the composer, where its approved copy is reviewed. */
  onReview: (post: PlanPostEntry) => void;
}

/**
 * A Plan card moved onto a free slot: whole, on every channel its post goes to,
 * only where the slot is free on each, and only while every delivery is queued
 * (or it is a draft). Each write — the move, its Undo — carries what the plan
 * read: one that no longer holds, or a delivery the plan did not know at that
 * time, writes nothing and the plan is read again. One write per post at a time.
 */
export function usePlanMove({ plan, blockWrite, reload, onChanged, onReview }: PlanMoveOptions) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const [moving, setMoving] = useState<ReadonlySet<string>>(new Set());
  const busy = useRef(new Set<string>());
  // Read as a toast's Undo is pressed, long after the render that offered it.
  const changed = useRef(onChanged);
  useEffect(() => { changed.current = onChanged; }, [onChanged]);

  const known = !!plan?.groupItems;

  /** Why this card does not move now (said), or null. */
  const refuse = useCallback((post: PlanPostEntry): boolean => {
    const block = planMoveBlock(post, known);
    if (block) toast(blockText(block, intl));
    return !!block;
  }, [known, intl]);

  const exclusive = useCallback(async (postId: string, run: () => Promise<void>): Promise<boolean> => {
    if (busy.current.has(postId)) return false;
    busy.current.add(postId);
    setMoving(new Set(busy.current));
    try {
      await run();
    } finally {
      busy.current.delete(postId);
      setMoving(new Set(busy.current));
    }
    return true;
  }, []);

  /** The channels of `post` with no free slot at `at`; null when one could not be read. */
  const takenAt = useCallback(async (post: PlanPostEntry, at: string): Promise<boolean | null> => {
    const free = freeAccountsAt(plan?.items ?? [], at);
    const inside = new Set((plan?.accounts ?? []).map((account) => account.id));
    if (post.rows.some((row) => inside.has(row.accountId) && !free.has(row.accountId))) return true;
    const ms = new Date(at).getTime();
    const answers = await Promise.all(
      post.rows.filter((row) => !inside.has(row.accountId)).map((row) =>
        getAccountSlots(row.accountId, { from: at, to: new Date(ms + MINUTE_MS).toISOString() })
          .then((answer) => !(answer.free ?? []).some((slot) => new Date(slot).getTime() === ms), () => null)),
    );
    if (answers.includes(true)) return true;
    return answers.includes(null) ? null : false;
  }, [plan]);

  const write = useCallback(async (post: PlanPostEntry, from: string, to: string): Promise<void> => {
    if (post.kind === "draft") {
      await sendTimes({ kind: "draft", postId: post.rows[0].postId! }, [{ id: post.rows[0].postId!, at: to }], from);
      return;
    }
    const ids = post.rows.map((row) => row.scheduledPostId!);
    await sendTimes(
      { kind: "rows", postId: post.rows[0].postId! },
      // The server's own strings, back too: an instant cut to the millisecond would read as changed.
      post.rows.map((row, i) => ({ id: ids[i], at: to === post.at ? row.at : to })),
      post.rows.map((row, i) => ({ id: ids[i], at: from === post.at ? row.at : from, status: "pending" as const })),
      true,
    );
  }, []);

  const failed = useCallback((err: unknown, post: PlanPostEntry) => {
    if (isLimitError(err)) return; // the upgrade dialog says it
    if (isApprovedCopyReview(err)) {
      toast(formatMessage({ id: "calendar.move.review_approved_copy", defaultMessage: "Open the post to review the copy before retrying" }));
      onReview(post);
      return;
    }
    toast.error(failedActionText(err, intl, formatMessage({ id: "studio.plan.move_failed", defaultMessage: "Couldn't move the post. Try again." })));
  }, [formatMessage, intl, onReview]);

  const undo = useCallback(async (post: PlanPostEntry, to: string) => {
    toast.dismiss(UNDO_TOAST_ID);
    const gone = () => toast(formatMessage({ id: "calendar.move.undo_changed", defaultMessage: "Couldn't undo — the post changed" }));
    const ran = await exclusive(post.rows[0].postId!, async () => {
      try {
        await write(post, to, post.at);
        analytics.capture("studio_plan_post_moved", { kind: post.kind, channel_count: post.rows.length, undo: true });
      } catch (err) {
        if (stale(err)) gone();
        else failed(err, post);
      }
      changed.current?.();
      reload();
    });
    if (!ran) gone();
  }, [exclusive, write, failed, reload, formatMessage]);

  const move = useCallback(async (post: PlanPostEntry, slot: PlanSlotEntry): Promise<void> => {
    const postId = post.rows[0].postId;
    if (!postId || blockWrite() || refuse(post)) return;
    await exclusive(postId, async () => {
      const taken = await takenAt(post, slot.at);
      if (taken !== false) {
        toast(taken
          ? formatMessage({ id: "studio.plan.move_not_free", defaultMessage: "That slot isn't free on all of this post's channels." })
          : blockText("unknown", intl));
        return;
      }
      // Another card of this post already there: the two become one, which an Undo would move whole.
      const ms = new Date(slot.at).getTime();
      const merges = [...(plan?.items ?? []), ...(plan?.groupItems ?? [])].some((item) =>
        item.kind === post.kind && item.postId === postId && new Date(item.at).getTime() === ms);
      try {
        await write(post, post.at, slot.at);
      } catch (err) {
        if (stale(err)) {
          toast(formatMessage({ id: "studio.plan.move_changed", defaultMessage: "This post changed in the meantime. The plan is up to date now." }));
          changed.current?.();
        } else failed(err, post);
        reload();
        return;
      }
      analytics.capture("studio_plan_post_moved", { kind: post.kind, channel_count: post.rows.length, undo: false });
      // Never back to a time that has gone by (a draft's date can be).
      const canUndo = !merges && (post.kind === "draft" || new Date(post.at).getTime() > Date.now());
      toast.success(formatMessage({ id: "studio.plan.moved", defaultMessage: "Moved to {time}" }, { time: formatSlotTime(slot.at, intl) }), {
        id: UNDO_TOAST_ID,
        duration: UNDO_MS,
        action: canUndo
          ? { label: formatMessage({ id: "calendar.move.undo", defaultMessage: "Undo" }), onClick: () => void undo(post, slot.at) }
          : undefined,
      });
      changed.current?.();
      reload();
    });
  }, [blockWrite, refuse, exclusive, takenAt, plan, write, failed, reload, undo, formatMessage, intl]);

  return {
    move, refuse,
    /** The posts whose write is on its way. */
    moving,
    /** A write is on its way (read when asked, not when rendered). */
    isWriting: useCallback(() => busy.current.size > 0, []),
  };
}
