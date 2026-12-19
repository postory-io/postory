"use client";

import { useEffect, useRef } from "react";
import { useAuth } from "@/hooks/useAuth";
import { useProcessingSession } from "@/contexts/ProcessingSessionContext";
import { getUserActiveTasks } from "@/services/sessions";
import { notifyCreditsSpent } from "@/services/usage";

const POLL_INTERVAL_MS = 4000;

export function ProcessingTasksPoller() {
  const { user, isAuthenticated } = useAuth();
  const { setProcessingSessions } = useProcessingSession();
  const inFlightRef = useRef(false);
  const activeRef = useRef<string[]>([]);
  // The endpoint needs a verified email: an unverified user got a 401 every tick.
  // Polling starts as soon as the refreshed user comes back verified.
  const canPoll = isAuthenticated && user?.is_email_verified === true;

  useEffect(() => {
    if (!canPoll) return;

    let cancelled = false;

    const poll = async () => {
      if (inFlightRef.current) return;
      if (typeof document !== "undefined" && document.hidden) return;
      inFlightRef.current = true;
      try {
        const res = await getUserActiveTasks();
        if (cancelled) return;
        const active = res.sessions.map((s) => s.sessionId);
        // A task that left the list was billed, its chat open or not (the user
        // may have left it mid-turn): the sidebar balance refetches.
        if (activeRef.current.some((id) => !active.includes(id))) notifyCreditsSpent();
        activeRef.current = active;
        setProcessingSessions(active);
      } catch {
        // Network/auth blip — leave previous state, next tick retries.
      } finally {
        inFlightRef.current = false;
      }
    };

    poll();
    const interval = setInterval(poll, POLL_INTERVAL_MS);
    const onVisibility = () => {
      if (!document.hidden) poll();
    };
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      cancelled = true;
      clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [canPoll, setProcessingSessions]);

  return null;
}
