import { useEffect, useState } from "react";

import { rowsOf } from "@/lib/calendarGroups";
import { deliveryIdOf } from "@/lib/calendarTimelineItems";
import { getWaitingDeliveries, type WaitingDelivery } from "@/services/platformDeletions";
import type { CalendarPostItem } from "@/types/calendar";

/**
 * Which of a calendar card's accounts still wait and can be stopped
 * (`StopWaitingDialog`), read while its menu or peek is open
 * and only for a card going out now.
 */
export function useWaitingRows(item: CalendarPostItem, open: boolean): { r: CalendarPostItem; delivery: WaitingDelivery }[] {
  const [waiting, setWaiting] = useState<WaitingDelivery[]>([]);
  const sending = rowsOf(item).filter((r) => !r.postStatus && r.status === "publishing");
  const reads = open && sending.length > 0;
  const { postId } = item;
  useEffect(() => {
    if (!reads) return;
    let live = true;
    getWaitingDeliveries(postId).then(
      (found) => { if (live) setWaiting(found); },
      (err: unknown) => console.error("Loading a post's waiting deliveries failed", err),
    );
    return () => {
      live = false;
      setWaiting([]); // each open reads its own
    };
  }, [reads, postId]);
  return sending.flatMap((r) => {
    const delivery = waiting.find((d) => d.delivery_id === deliveryIdOf(r));
    return delivery ? [{ r, delivery }] : [];
  });
}
