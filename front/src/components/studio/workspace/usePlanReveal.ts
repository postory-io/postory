import { useEffect, useRef, type RefObject } from "react";

/**
 * Scrolls the panel to a receipt's item, once per `revealKey`, when the plan that
 * holds it is on screen: after its load, however long that takes. A plan without
 * the item (moved or gone since) ends it: nothing jumps later.
 */
export function usePlanReveal({ listRef, itemId, revealKey, ready, shown }: {
  listRef: RefObject<HTMLElement | null>;
  itemId?: string | null;
  /** 0: nothing to scroll to. */
  revealKey: number;
  /** On screen, with the plan this key is about. */
  ready: boolean;
  /** What is listed: the list is looked through again as it changes. */
  shown: unknown;
}): void {
  const done = useRef(0);
  useEffect(() => {
    if (!ready || !revealKey || done.current === revealKey) return;
    done.current = revealKey;
    const list = listRef.current;
    const box = list?.closest<HTMLElement>("[role=tabpanel]");
    const row = itemId ? list?.querySelector<HTMLElement>(`[data-plan-item="${CSS.escape(itemId)}"]`) : null;
    if (!box || !row) return;
    // The box alone (scrollIntoView would move the panel sideways too), the row in the middle of what the controls leave.
    const controls = list!.parentElement?.firstElementChild?.getBoundingClientRect().height ?? 0;
    const at = row.getBoundingClientRect();
    box.scrollTop += at.top - box.getBoundingClientRect().top - controls - (box.clientHeight - controls - at.height) / 2;
  }, [listRef, itemId, revealKey, ready, shown]);
}
