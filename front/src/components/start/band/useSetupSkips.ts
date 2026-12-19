"use client";

import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { useAuth } from "@/hooks/useAuth";
import { setOnboardingFlag, skipOnboardingStep, unskipOnboardingStep } from "@/services/onboarding";

import { SETUP_DONE_FLAG, SKIP_KEYS, skippedSteps, type SetupStepId } from "./setupSteps";

/** How long the "Setup done" toast offers Undo; the finished flag waits as long after a skip. */
export const UNDO_MS = 6000;

/**
 * Skips and undos under way, shared by every surface that shows setup (Home's
 * checklist and lead, the header's panel): one press shows on all of them at
 * once, before the user's refreshed `onboarding_checklist` lands.
 */
let pending: ReadonlyMap<SetupStepId, boolean> = new Map();
/** When a skip last finished setup: the finished flag waits out its toast's Undo. */
let finishedBySkipAt = 0;
const listeners = new Set<() => void>();

function setPending(id: SetupStepId, value: boolean | undefined) {
  const next = new Map(pending);
  if (value === undefined) next.delete(id);
  else next.set(id, value);
  pending = next;
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

const snapshot = () => pending;

/**
 * The optional steps this user skipped (their `onboarding_checklist`, with the
 * presses still under way on top), and Skip and Undo. A skip that finishes
 * setup says so in a toast with its own Undo: the checklist is gone by then.
 */
export function useSetupSkips(): {
  skipped: ReadonlySet<SetupStepId>;
  skip: (id: SetupStepId, options?: { finishes?: boolean }) => void;
  undo: (id: SetupStepId) => void;
} {
  const intl = useIntl();
  const { user, refreshUser } = useAuth();
  const overlay = useSyncExternalStore(subscribe, snapshot, snapshot);
  const checklist = user?.onboarding_checklist ?? null;

  const skipped = useMemo(() => {
    const ids = skippedSteps(checklist);
    for (const [id, value] of overlay) {
      if (value) ids.add(id);
      else ids.delete(id);
    }
    return ids;
  }, [checklist, overlay]);

  const write = useCallback(
    async (id: SetupStepId, value: boolean) => {
      const key = SKIP_KEYS[id];
      if (!key) return;
      setPending(id, value);
      try {
        await (value ? skipOnboardingStep(key) : unskipOnboardingStep(key));
        await refreshUser();
      } catch (error) {
        console.error("Failed to save a setup skip:", error);
        toast.error(intl.formatMessage({ id: "start.band.setup.skip_failed", defaultMessage: "Couldn’t save that. Please try again." }));
      } finally {
        setPending(id, undefined);
      }
    },
    [intl, refreshUser],
  );

  const undo = useCallback((id: SetupStepId) => void write(id, false), [write]);

  const skip = useCallback(
    (id: SetupStepId, { finishes = false }: { finishes?: boolean } = {}) => {
      void write(id, true);
      if (finishes) {
        finishedBySkipAt = Date.now();
        toast.success(intl.formatMessage({ id: "start.band.setup.finished", defaultMessage: "Setup done" }), {
          duration: UNDO_MS,
          action: {
            label: intl.formatMessage({ id: "start.band.setup.undo", defaultMessage: "Undo" }),
            onClick: () => undo(id),
          },
        });
      }
    },
    [intl, undo, write],
  );

  return { skipped, skip, undo };
}

/**
 * The one finished-flag write, shared: Home's band and the header panel both
 * watch setup, but only the first to see it finished schedules the write
 * (`pendingFor`), and a user's flag is written once (`writtenFor`).
 */
let pendingFor: { userId: string; timer: number } | null = null;
let writtenFor: string | null = null;

function cancelPending() {
  if (pendingFor) window.clearTimeout(pendingFor.timer);
  pendingFor = null;
}

/**
 * Setup finished (every step done or skipped): write `start_setup_done` once,
 * so it never comes back. Right after a skip it waits out the toast's Undo
 * (an Undo meanwhile cancels it). Never in view mode: setup is done on a plan.
 */
export function useRecordSetupDone({ enabled, finished }: { enabled: boolean; finished: boolean }) {
  const { user, refreshUser } = useAuth();
  const userId = user?.id ?? null;
  const setupDone = user?.onboarding_checklist?.[SETUP_DONE_FLAG] === true;
  useEffect(() => {
    if (!enabled || setupDone || !userId) return;
    if (!finished) {
      // Undone (the toast's Undo): the write waiting for it goes.
      if (pendingFor?.userId === userId) cancelPending();
      return;
    }
    if (writtenFor === userId || pendingFor?.userId === userId) return;
    cancelPending();
    const timer = window.setTimeout(
      () => {
        pendingFor = null;
        writtenFor = userId;
        setOnboardingFlag(SETUP_DONE_FLAG)
          .then(() => refreshUser())
          .catch((error: unknown) => {
            writtenFor = null;
            console.error("Failed to record the finished setup:", error);
          });
      },
      Math.max(0, finishedBySkipAt + UNDO_MS - Date.now()),
    );
    pendingFor = { userId, timer };
  }, [enabled, setupDone, finished, userId, refreshUser]);
}
