"use client";

import { useCallback, useContext, useMemo } from "react";

import { AuthContext } from "@/contexts/AuthContext";
import { usePlanStatus } from "@/hooks/usePlanStatus";
import { accessState, type AccessState } from "@/lib/access";
import { notifyLimitError } from "@/services/api";

export interface AccessStateInfo {
  /** active | trialing | lapsed — the only entitlement value a UI branches on. */
  state: AccessState;
  /** View mode: everything opens and drafts save, the rest asks for a plan. */
  isReadOnly: boolean;
  plan: string | null;
  /**
   * For an act view mode does not have: opens the plans, the trial first, and answers
   * true — the caller stops. False for everyone else.
   */
  planFirst: () => boolean;
}

/** The signed-in account's access, for gating and copy. All the reasoning is in `lib/access.ts`. */
export function useAccessState(): AccessStateInfo {
  // Read without `useAuth`'s demand for a provider: a surface outside one has nobody to gate.
  const user = useContext(AuthContext)?.user ?? null;
  // The plan once something read it: newer than the user's own copy right after a trial starts.
  const { status } = usePlanStatus({ enabled: false });
  const state = accessState(status?.access_state ? status : user);
  const isReadOnly = state === "lapsed";
  const planFirst = useCallback(() => {
    if (isReadOnly) notifyLimitError({ code: "subscription_required" });
    return isReadOnly;
  }, [isReadOnly]);

  return useMemo(
    () => ({ state, isReadOnly, plan: user?.plan ?? null, planFirst }),
    [state, isReadOnly, user?.plan, planFirst],
  );
}
