import { useEffect, useRef } from "react";

import { drawingImages } from "@/components/chat/cards/imageCardTurns";
import type { ActionCard } from "@/types/session";
import { notifyCreditsSpent } from "@/services/usage";

/**
 * An image card that stops drawing on a read was charged then (a stopped turn's draw
 * lands after the turn ended): the header's balance is read anew.
 */
export function useDrawnImageCharges(messages: ReadonlyArray<{ cards?: ActionCard[] | null }> | null | undefined) {
  const drawing = drawingImages(messages);
  const before = useRef(drawing);
  useEffect(() => {
    if (drawing < before.current) notifyCreditsSpent();
    before.current = drawing;
  }, [drawing]);
}
