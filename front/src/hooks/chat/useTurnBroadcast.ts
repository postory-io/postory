"use client";

import { useEffect, useRef } from "react";

import { useProcessingSession } from "@/contexts/ProcessingSessionContext";
import { notifyCreditsSpent } from "@/services/usage";

/**
 * What the app outside a chat learns about its turn: the rail marks the session
 * busy while it runs (and disables its delete), and a turn that ended — done,
 * stopped or failed — refetches the sidebar credit balance. The worker bills the
 * turn before it clears the task key, so usage already holds the charge.
 */
export function useTurnBroadcast(sessionId: string, isProcessing: boolean): void {
  const { addProcessingSession, removeProcessingSession } = useProcessingSession();
  useEffect(() => {
    if (isProcessing) {
      addProcessingSession(sessionId);
    } else {
      removeProcessingSession(sessionId);
    }
    return () => removeProcessingSession(sessionId);
  }, [isProcessing, sessionId, addProcessingSession, removeProcessingSession]);

  const wasProcessing = useRef(false);
  useEffect(() => {
    const ended = wasProcessing.current && !isProcessing;
    wasProcessing.current = isProcessing;
    if (ended) notifyCreditsSpent();
  }, [isProcessing]);
}
