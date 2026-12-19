"use client";

import { useEffect } from "react";

import { useAccessState } from "@/hooks/useAccessState";

/**
 * The connect windows' gate: an account in view mode connects nothing, so opening one
 * asks for the plan instead, wherever it was opened from. Returns whether it may show.
 */
export function usePlanGatedOpen(open: boolean, onOpenChange: (open: boolean) => void): boolean {
  const { isReadOnly, planFirst } = useAccessState();
  const refused = open && isReadOnly;
  useEffect(() => {
    if (!refused) return;
    planFirst();
    onOpenChange(false);
    // Once per opening: the caller's handler may be a new function on each render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refused]);
  return open && !isReadOnly;
}
