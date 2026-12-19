"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useLiveRefresh } from "@/components/calendar/liveRefresh";
import { useClientNow } from "@/hooks/useClientNow";
import { fetchSessionPlan, type SessionPlan } from "@/services/studioPlan";

import { dayStartOf, weekEndOf, weekStartOf } from "./planDates";

/** How long the Plan waits for its week before it says so (Try again). */
const PLAN_TIMEOUT_MS = 20_000;

/** The seven local days from `weekStart` of an eight-day answer: a week with a clock change is 167 or 169 hours. */
function cutToWeek(plan: SessionPlan, weekStart: string): SessionPlan {
  const end = weekEndOf(weekStart);
  const within = (item: { at: string }) => new Date(item.at) < new Date(end);
  return { ...plan, end, items: plan.items.filter(within), groupItems: plan.groupItems?.filter(within) };
}

export interface PlanLoadOptions {
  active: boolean;
  sessionId: string;
  /** The composer's accounts (`accountIds`), joined. */
  accounts: string;
  weekStart: string;
  onWeekStartChange: (weekStart: string) => void;
  onDayChange: (day: string) => void;
  followChatWeek: boolean;
  refreshKey: number;
  /** A drag or a write is under way: the plan stays as it is until it ends. */
  held: () => boolean;
}

/**
 * The Plan's week: one load for Day and Week, again on each change while it is on
 * screen, when the window regains the focus and each minute while a post is going out.
 */
export function usePlanLoad({
  active, sessionId, accounts, weekStart, onWeekStartChange, onDayChange, followChatWeek, refreshKey, held,
}: PlanLoadOptions) {
  // A plan belongs to the chat and week it was asked for: another week's never stands in.
  // The composer's accounts too: an empty chat's pick in "Write for" shows that week.
  const planKey = `${sessionId}|${weekStart}|${accounts}`;
  const [loaded, setLoaded] = useState<{ key: string; plan: SessionPlan; refreshKey: number } | null>(null);
  const [failedKey, setFailedKey] = useState<string | null>(null);
  const plan = loaded?.key === planKey ? loaded.plan : null;
  const failed = failedKey === planKey;
  const [reloads, setReloads] = useState(0);
  const reload = useCallback(() => setReloads((count) => count + 1), []);
  // A minute's tick: a slot whose time has gone leaves the list.
  const clock = useClientNow();
  const [loadedAt, setLoadedAt] = useState(() => new Date().toISOString());
  const now = clock && clock.toISOString() > loadedAt ? clock.toISOString() : loadedAt;
  // The first load of this chat's Plan on the current week: if the chat's posts
  // all fall in a later week, open that week instead (once — a week the user or
  // a receipt picked is kept).
  const followChat = useRef<string | null>(null);
  const stopFollowing = useCallback(() => { followChat.current = sessionId; }, [sessionId]);
  // Read as a load lands, never a reason to load: a day picked within the week turns it off.
  const follows = useRef(followChatWeek);
  useEffect(() => { follows.current = followChatWeek; }, [followChatWeek]);

  useEffect(() => {
    if (!active) return;
    let live = true;
    const key = `${sessionId}|${weekStart}|${accounts}`;
    // A plan that does not come (the server busy or restarting) is said as a failure with
    // Try again, never an endless "Loading your plan…".
    // The timer says so itself: an aborted `apiRequest` never settles (services/api.ts).
    const timeout = new AbortController();
    const timer = window.setTimeout(() => {
      timeout.abort();
      if (live) setFailedKey(key);
    }, PLAN_TIMEOUT_MS);
    fetchSessionPlan(sessionId, { start: weekStart, days: 8, signal: timeout.signal, connectionIds: accounts ? accounts.split(",") : undefined })
      .then((answer) => {
        if (!live) return;
        const next = cutToWeek(answer, weekStart);
        if (followChat.current !== sessionId) {
          followChat.current = sessionId;
          const beyond = (at: string | null) => !!at && new Date(at) >= new Date(next.end);
          // This chat's first post ahead; else, a week with no post left from now (Sunday
          // night: showed the empty week ending), the next post of any chat.
          const weekLeft = next.items.some((item) => item.kind !== "slot" && new Date(item.at) >= new Date());
          const first = beyond(next.chatFirstAt) ? next.chatFirstAt : !weekLeft && beyond(next.nextAt) ? next.nextAt : null;
          if (follows.current && weekStart === weekStartOf(new Date()) && first) {
            onWeekStartChange(weekStartOf(new Date(first)));
            onDayChange(dayStartOf(new Date(first)));
            return;
          }
        }
        setLoaded({ key, plan: next, refreshKey });
        setFailedKey(null);
        setLoadedAt(new Date().toISOString());
      })
      .catch(() => { if (live) setFailedKey(key); })
      .finally(() => window.clearTimeout(timer));
    return () => { live = false; window.clearTimeout(timer); };
  }, [active, sessionId, weekStart, accounts, refreshKey, reloads, onWeekStartChange, onDayChange]);

  // Another app's change shows on the way back to the window; a post going out, each minute.
  const live = (plan?.items ?? []).flatMap((item) =>
    item.kind === "scheduled" ? [{ status: item.status ?? "", scheduledAt: item.at }] : []);
  useLiveRefresh(live, () => { if (active && plan && !held()) reload(); });

  const retry = useCallback(() => {
    setFailedKey(null);
    reload();
  }, [reload]);

  return {
    planKey, plan, failed, now, reload, retry, stopFollowing,
    /** The plan on screen is the one of this `refreshKey` (or the newer one never came). */
    settled: !!plan && (loaded?.refreshKey === refreshKey || failed),
  };
}
