"use client";

import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { usePublishNowCheck } from "@/components/post/publishNowGuard";
import { rowsOf } from "@/lib/calendarGroups";
import { draftTargetIds } from "@/lib/calendarTimelineItems";
import type { CalendarPostItem } from "@/types/calendar";
import { markPublishIntent } from "./publishIntent";
import { postScheduleEligibility } from "./postScheduleEligibility";
import type { usePostScheduleActions } from "./usePostScheduleActions";

const NEVER_BLOCK = () => false;

/**
 * A calendar card's "Publish now…", the same in its "⋯" and in its peek (a
 * Month row's only menu). One delivery asks in its own confirm; a draft, and one
 * post queued on several accounts, opens the composer with its accounts under
 * Publish now (`markPublishIntent`), where each is checked first.
 */
export function useCardPublishNow(
  item: CalendarPostItem,
  delivery: Pick<ReturnType<typeof usePostScheduleActions>, "canPublish" | "openPublish">,
  onOpen: () => void,
) {
  const blockWrite = useOptionalCalendarGate()?.blockWrite ?? NEVER_BLOCK;
  const check = usePublishNowCheck();
  const rows = rowsOf(item);
  const isDraft = item.postStatus === "draft";
  const inComposer = isDraft || rows.length > 1;
  const canPublishNow = isDraft
    ? !!item.socialConnectionId || draftTargetIds(item).length > 0
    : !item.postStatus && (inComposer
      ? rows.some((r) => postScheduleEligibility({ item: r }).canPublish)
      : delivery.canPublish);
  /** True when the card's own confirm flow began (`delivery.publishFlow`). */
  const publishNow = (): boolean => {
    if (blockWrite()) return false;
    if (inComposer) {
      markPublishIntent(item.postId);
      onOpen();
      return false;
    }
    // An account that needs a reconnect says so instead of a confirm.
    if (!check(item.socialConnectionId)) return false;
    delivery.openPublish();
    return true;
  };
  return { canPublishNow, publishNow };
}
