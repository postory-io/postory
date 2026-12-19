"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { useAccessState } from "@/hooks/useAccessState";
import { useAuth } from "@/hooks/useAuth";
import { CALENDAR_POSTS_ADDED } from "@/lib/calendarFeedEvents";
import { getHomeSetup } from "@/services/home";
import { listPendingApprovals } from "@/services/mcp";
import { setOnboardingFlag } from "@/services/onboarding";
import { NOTIFICATIONS_CHANGED_EVENT } from "@/types/notification";

import { boardShows, pickBoard, SETUP_KEY, type BandApproval, type Board } from "./board";
import { hiddenFlag, hiddenKeys, seenFlag, seenKeys } from "./flags";
import { SETUP_DONE_FLAG, setupFinished, setupSteps, type HomeSetup } from "./setupSteps";
import { triedSteps } from "./trySteps";
import { useRecordSetupDone, useSetupSkips } from "./useSetupSkips";

interface Reads {
  setup: HomeSetup | null;
  approvals: BandApproval[] | null;
}

const settled = <T,>(r: PromiseSettledResult<T>): T | null => (r.status === "fulfilled" ? r.value : null);

/**
 * One read at a time, shared: two mounts at once (React's dev double effect, a
 * remount) take the read already out instead of asking again.
 */
let inFlight: Promise<Reads> | null = null;
function readShared(): Promise<Reads> {
  inFlight ??= readAll().finally(() => {
    inFlight = null;
  });
  return inFlight;
}

/** The reads the rules need, each null when it failed (what needs it stays out; the failure is logged). */
async function readAll(): Promise<Reads> {
  const [setup, approvals] = await Promise.allSettled([getHomeSetup(), listPendingApprovals()]);
  for (const r of [setup, approvals]) {
    if (r.status === "rejected") console.error("Failed to read a start page band fact:", r.reason);
  }
  return {
    setup: settled(setup),
    approvals: settled(approvals)?.items ?? null,
  };
}

/**
 * The board for this user (`pickBoard` over what we know), or null while the
 * reads it depends on are out (the band holds its place).
 *
 * The facts: the user (verified, `onboarding_checklist` flags: the
 * finished setup, the skipped setup steps, every hidden block and when) and two reads — the setup
 * facts and pending AI-app approvals. An unverified user
 * can act on none of them (each answers 401) and asks nothing. The reads re-run
 * when the tab comes back, so a step finished elsewhere (an AI app connected in
 * another tab) ticks on return; approvals also when one is decided.
 */
export function useStartBand() {
  const intl = useIntl();
  const { user, refreshUser } = useAuth();
  const { isReadOnly } = useAccessState();
  const verified = user?.is_email_verified === true;
  const email = user?.email;
  const canChange = user?.can_change_email === true;
  const bounced = user?.email_bounced === true;
  const checklist = user?.onboarding_checklist ?? null;
  const [hiddenNow, setHiddenNow] = useState<ReadonlyMap<string, number>>(new Map());
  const [reads, setReads] = useState<Reads | null>(null);
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(() => {
    void readShared().then((next) => {
      setReads(next);
      setNow(Date.now());
    });
  }, []);

  useEffect(() => {
    if (!verified) return;
    load();
    const onVisible = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener(NOTIFICATIONS_CHANGED_EVENT, load);
    window.addEventListener(CALENDAR_POSTS_ADDED, load);
    window.addEventListener("focus", onVisible);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener(NOTIFICATIONS_CHANGED_EVENT, load);
      window.removeEventListener(CALENDAR_POSTS_ADDED, load);
      window.removeEventListener("focus", onVisible);
    };
  }, [verified, load]);

  // A pending approval lives minutes: its strip goes when it expires.
  // (`now` also dates the board's New pills and lapsing AI-app tile.)
  useEffect(() => {
    const ends = (reads?.approvals ?? [])
      .map((a) => (a.expires_at ? Date.parse(a.expires_at) : NaN))
      .filter((at) => at > Date.now());
    if (ends.length === 0) return;
    const timer = window.setTimeout(() => setNow(Date.now()), Math.min(...ends) - Date.now() + 500);
    return () => window.clearTimeout(timer);
  }, [reads?.approvals, now]);

  const hidden = useMemo(() => {
    const keys = new Map([...hiddenKeys(checklist), ...hiddenNow]);
    if (checklist?.skipped_all === true) keys.set(SETUP_KEY, null);
    return keys;
  }, [checklist, hiddenNow]);
  const seen = useMemo(() => seenKeys(checklist), [checklist]);
  const tried = useMemo(() => triedSteps(checklist), [checklist]);
  const setupDone = checklist?.[SETUP_DONE_FLAG] === true;
  const { skipped, skip, undo } = useSetupSkips();

  const loading = verified && reads === null;
  const board: Board | null = useMemo(() => {
    if (loading) return null;
    return pickBoard({
      now,
      verified,
      verification: !verified && email ? { email, canChange, bounced } : undefined,
      setup: reads?.setup ?? null,
      setupDone,
      skipped,
      hidden,
      seen,
      approvals: reads?.approvals ?? null,
      tried,
    });
  }, [loading, now, verified, email, canChange, bounced, reads, setupDone, skipped, hidden, seen, tried]);

  // Every step done or skipped: the checklist is gone for good. Never
  // recorded in view mode: what it shows waits for the plan.
  const setup = reads?.setup ?? null;
  const finished = setup !== null && setupFinished(setupSteps(setup, skipped));
  useRecordSetupDone({ enabled: verified && !isReadOnly, finished });

  // What lapses dates its first showing once, in whatever form it shows.
  const seenWritten = useRef(new Set<string>());
  useEffect(() => {
    if (!board || !boardShows(board, "ai-connect")) return;
    const key = "ai_connect";
    if (seen.has(key) || seenWritten.current.has(key)) return;
    seenWritten.current.add(key);
    setOnboardingFlag(seenFlag(key)).catch((error: unknown) => {
      seenWritten.current.delete(key);
      console.error("Failed to date a start page tile:", error);
    });
  }, [board, seen]);

  /** A tile's or panel's Hide: gone at once, then held by the account flag. */
  const hide = useCallback(
    async (dismissKey: string) => {
      setHiddenNow((prev) => new Map(prev).set(dismissKey, Date.now()));
      const clearPending = () =>
        setHiddenNow((prev) => {
          const next = new Map(prev);
          next.delete(dismissKey);
          return next;
        });
      try {
        await setOnboardingFlag(hiddenFlag(dismissKey));
        await refreshUser();
        // Keep only the persisted hide so Show setup can undo it on this page.
        if (dismissKey === SETUP_KEY) clearPending();
      } catch (error) {
        clearPending();
        console.error("Failed to hide a start page tile:", error);
        toast.error(
          intl.formatMessage({
            id: "start.band.hide_failed",
            defaultMessage: "Couldn’t hide this. Please try again.",
          }),
        );
      }
    },
    [intl, refreshUser],
  );

  return { board, setup, hide, reload: load, skip, undo };
}
