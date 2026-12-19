import { useState } from "react";
import { usePublishTask } from "@/components/post/publishing/publishingContext";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { rowsOf } from "@/lib/calendarGroups";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";
import { deliveryIdOf } from "@/lib/calendarTimelineItems";
import type { CalendarPostItem } from "@/types/calendar";

const NEVER_BLOCK = () => false;

/**
 * A card's failed "Publish now" deliveries, retried as one batch on the very
 * deliveries that failed (the failures dialog's and the "Didn't reach" strip's
 * Retry), for the peek's Retry. Null when the card has none: a
 * failed schedule keeps its own Retry behind Open and the "⋯" menu.
 */
export function useDirectRetry(item: CalendarPostItem, onChanged?: (patch?: PostFeedPatch) => void, onDone?: () => void) {
  const { dispatchBatch } = usePublishTask();
  const blockWrite = useOptionalCalendarGate()?.blockWrite ?? NEVER_BLOCK;
  const [busy, setBusy] = useState(false);
  const rows = rowsOf(item);
  const failed = rows.filter((r) => r.delivery === "direct" && r.status === "failed");
  if (failed.length === 0) return null;

  const start = async () => {
    if (busy || blockWrite()) return;
    setBusy(true);
    try {
      const accepted = await dispatchBatch(
        item.postId,
        failed.map((r) => r.socialConnectionId),
        undefined,
        failed.map(deliveryIdOf),
      );
      if (!accepted) return;
      onDone?.();
      // The card is these failures alone: it goes now; else the page reads the post again.
      if (onChanged && failed.length === rows.length) onChanged({ id: item.id, removed: true });
      else onChanged?.();
    } finally {
      setBusy(false);
    }
  };
  return { busy, start };
}
