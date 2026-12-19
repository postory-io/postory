"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { IntlShape } from "react-intl";
import { toast } from "sonner";
import { safeLocalStorage } from "@/lib/safeStorage";
import { useAuth } from "@/hooks/useAuth";
import type { ActiveTask, ActiveBatch } from "./publishingContext";
import { activeBatchesKey, LEGACY_ACTIVE_BATCHES_KEY } from "./publishingPersistence";

export function usePublishingState(intl: IntlShape) {
  const { user, isAuthenticated, isLoading: isAuthLoading } = useAuth();
  const userId = user?.id ?? null;
  // The keyed provider gives each sign-in its own token, including A → B → A.
  const ownerRef = useRef({ userId });
  const captureOwner = useCallback(() => ownerRef.current, []);
  const isCurrentOwner = useCallback((owner: { userId: string | null }) =>
    owner.userId !== null && ownerRef.current === owner, []);
  const [activeTasks, setActiveTasks] = useState<ActiveTask[]>([]);
  const activeTasksRef = useRef<ActiveTask[]>([]);
  useEffect(() => { activeTasksRef.current = activeTasks; }, [activeTasks]);
  const [activeBatches, setActiveBatches] = useState<ActiveBatch[]>([]);
  const activeBatchesRef = useRef<ActiveBatch[]>([]);
  useEffect(() => { activeBatchesRef.current = activeBatches; }, [activeBatches]);
  const persistBatches = useCallback((batches: ActiveBatch[]) => {
    if (!userId || ownerRef.current.userId !== userId) return;
    const serializable = batches.map(({ batchId, taskIds, postId, connectionIds, quiet }) => ({
      batchId, taskIds, postId, connectionIds, ...(quiet ? { quiet } : {}),
    }));
    safeLocalStorage.setItem(activeBatchesKey(userId), JSON.stringify(serializable));
  }, [userId]);

  const restoredForRef = useRef<string | null>(null);

  useEffect(() => {
    ownerRef.current = { userId };
    return () => {
      ownerRef.current = { userId: null };
      activeBatchesRef.current.forEach((batch) => toast.dismiss(batch.toastId));
      activeTasksRef.current.forEach((task) => toast.dismiss(task.toastId));
    };
  }, [userId]);

  // Restore only once we know WHO is signed in: the provider is mounted in the
  // root layout, so without this the resume toast also appeared on /login and on
  // public pages, polling a 401 every two seconds.
  useEffect(() => {
    safeLocalStorage.removeItem(LEGACY_ACTIVE_BATCHES_KEY);
    if (isAuthLoading || !isAuthenticated || !userId) return;
    if (restoredForRef.current === userId) return;
    restoredForRef.current = userId;
    const key = activeBatchesKey(userId);
    try {
      const raw = safeLocalStorage.getItem(key);
      if (!raw) return;
      const saved = JSON.parse(raw) as Omit<ActiveBatch, "toastId">[];
      setActiveBatches(saved.map((batch) => ({
        ...batch,
        // A thread between parts goes on with no toast: its card says when the next part goes.
        toastId: batch.quiet ? batch.batchId : toast.loading(
          intl.formatMessage(
            {
              id: "publish.toast.resuming",
              defaultMessage: "Resuming publish to {count, plural, one {# channel} other {# channels}}...",
            },
            { count: batch.connectionIds.length },
          ),
          { duration: Infinity },
        ),
      })));
    } catch {
      safeLocalStorage.removeItem(key);
    }
  }, [intl, isAuthenticated, isAuthLoading, userId]);

  return { activeTasks, setActiveTasks, activeTasksRef, activeBatches,
    setActiveBatches, activeBatchesRef, persistBatches, userId,
    captureOwner, isCurrentOwner,
    isAuthenticated, isAuthLoading, isVerified: user?.is_email_verified === true };
}

export type PublishingState = ReturnType<typeof usePublishingState>;
