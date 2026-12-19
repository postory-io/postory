"use client";

import { useCallback, useEffect, useState } from "react";

import { CALENDAR_POSTS_ADDED } from "@/lib/calendarFeedEvents";
import { getHomeSetup } from "@/services/home";
import { CREDITS_SPENT_EVENT } from "@/services/usage";

import { setupProgress, setupSteps, type HomeSetup, type SetupProgress, type SetupStep, type SetupStepId } from "./setupSteps";
import { useSetupSkips } from "./useSetupSkips";

/**
 * Setup as Home's checklist counts it (`setupSteps` over `GET /api/home/setup`),
 * for a surface off Home — the header's Setup pill and panel. Read while
 * `enabled`, again when the tab comes back (a step finished in another tab, an
 * AI app connected), when a chat turn ends or posts land in the calendar (the
 * first post made in this tab: the pill stayed at 3) and on `reload`. Null until the first read lands; a failed
 * read keeps the last one. The user's skips count (`useSetupSkips`), shared
 * with Home's checklist.
 */
export function useSetupProgress(enabled: boolean): {
  setup: HomeSetup | null;
  steps: SetupStep[];
  progress: SetupProgress | null;
  reload: () => void;
  skip: (id: SetupStepId, options?: { finishes?: boolean }) => void;
  undo: (id: SetupStepId) => void;
} {
  const [setup, setSetup] = useState<HomeSetup | null>(null);
  const { skipped, skip, undo } = useSetupSkips();

  const reload = useCallback(() => {
    getHomeSetup()
      .then(setSetup)
      .catch((error: unknown) => console.error("Failed to read the setup steps:", error));
  }, []);

  useEffect(() => {
    if (!enabled) return;
    reload();
    const onVisible = () => {
      if (document.visibilityState === "visible") reload();
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    window.addEventListener(CREDITS_SPENT_EVENT, reload);
    window.addEventListener(CALENDAR_POSTS_ADDED, reload);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
      window.removeEventListener(CREDITS_SPENT_EVENT, reload);
      window.removeEventListener(CALENDAR_POSTS_ADDED, reload);
    };
  }, [enabled, reload]);

  const steps = setup ? setupSteps(setup, skipped) : [];
  return { setup, steps, progress: setup ? setupProgress(steps) : null, reload, skip, undo };
}
