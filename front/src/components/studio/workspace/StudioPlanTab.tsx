"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { shiftCalendarPeriod } from "@/components/calendar/calendarPeriodNavigation";
import { PostRowBox } from "@/components/post/PostsByDateList";
import { Button } from "@/components/ui/button";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { cn } from "@/lib/utils";

import { PlanControls } from "./PlanControls";
import { PlanDay, PlanDayStrip } from "./PlanDay";
import { usePlanDrag, type PlanEntryActions } from "./PlanEntries";
import { PlanDisconnectedNote, PlanNotes } from "./PlanNotes";
import { PlanWeek } from "./PlanWeek";
import { dayStartOf, weekBeside } from "./planDates";
import { dayKey, daysOf, freeAccountsAt, planDays } from "./planItems";
import type { PlanItemView, PlanSlotPost, PlanViewMode, StudioAccountRef } from "./types";
import { usePlanItemEditor } from "./usePlanItemEditor";
import { usePlanLoad } from "./usePlanLoad";
import { usePlanMove } from "./usePlanMove";
import { usePlanReveal } from "./usePlanReveal";

export interface StudioPlanTabProps {
  /** On screen: the week loads only then (and again on each change while it is). */
  active: boolean;
  sessionId: string;
  needsAccount?: boolean;
  /** The accounts picked in the composer ("Write for"): their week, before a first message saves them on the chat. */
  accountIds?: string[];
  /** The seven days shown: their first day, local midnight, ISO (`weekStartOf`, or `dayStartOf` for a reply's range). */
  weekStart: string;
  onWeekStartChange: (weekStart: string) => void;
  view: PlanViewMode;
  onViewChange: (view: PlanViewMode) => void;
  /** The day the plan is on (local midnight, ISO), one of the seven. */
  day: string;
  /** Another day: the panel moves the week with it when it lies outside. */
  onDayChange: (day: string) => void;
  /** The channels shown; empty: all. */
  channels: string[];
  onChannelsChange: (channels: string[]) => void;
  /** A free slot clicked: its time and the channels it is free on. None: the rows are not controls. */
  onPickSlot?: (at: string, channelIds: string[]) => void;
  /** The chat's posts with no time: a slot's click offers them beside a new post. */
  slotPosts?: readonly PlanSlotPost[];
  onSchedulePost?: (postId: string, at: string) => void;
  /** Another user's chat: nothing moves, opens or is picked. */
  readOnly?: boolean;
  /** Nothing named a week yet: the first load opens on the chat's first post's week when it is later. */
  followChatWeek?: boolean;
  /** A receipt's item: ringed. */
  highlightedId?: string | null;
  /** Bumped as a receipt opens the plan on that item: scrolled to once it is on screen. */
  revealKey?: number;
  /** Bumped when a turn or a receipt changed the calendar: the week reloads. */
  refreshKey: number;
  /** A move landed: the chat's posts may show it (their placement). */
  onChanged?: () => void;
}

/**
 * The work panel's Plan tab: the chat accounts' week from
 * `GET /api/sessions/{id}/plan` — free slots, scheduled posts and dated drafts,
 * this chat's highlighted — as a Week or one Day of it (one load for both). A queued
 * post or a dated draft drags whole onto a free slot of all its channels
 * (`usePlanMove`); a click on a slot starts a post there.
 */
export function StudioPlanTab({
  active, sessionId, needsAccount = false, accountIds, weekStart, onWeekStartChange, view, onViewChange, day, onDayChange,
  channels, onChannelsChange, onPickSlot, slotPosts, onSchedulePost, readOnly = false, followChatWeek = false, highlightedId, revealKey = 0,
  refreshKey, onChanged,
}: StudioPlanTabProps) {
  const { formatMessage } = useIntl();
  const gate = useOptionalCalendarGate();
  const blockWrite = useCallback(() => gate?.blockWrite() ?? false, [gate]);
  const accounts = (accountIds ?? []).join(",");
  // A refresh waits for a drag or a write to end.
  const held = useRef(false);
  const writing = useRef<() => boolean>(() => false);
  const { planKey, plan, failed, now, reload, retry: loadAgain, stopFollowing, settled } = usePlanLoad({
    active, sessionId, accounts, weekStart, onWeekStartChange, onDayChange, followChatWeek, refreshKey,
    held: () => held.current || writing.current(),
  });

  const afterEdit = useCallback(() => {
    reload();
    onChanged?.();
  }, [reload, onChanged]);
  const editor = usePlanItemEditor(sessionId, afterEdit);
  const { openItem } = editor;
  const mover = usePlanMove({
    plan, blockWrite, reload, onChanged,
    onReview: useCallback((post: { rows: PlanItemView[] }) => { void openItem(post.rows[0]); }, [openItem]),
  });
  const drag = usePlanDrag(mover.refuse);
  useEffect(() => { writing.current = mover.isWriting; }, [mover.isWriting]);
  useEffect(() => { held.current = drag.post !== null; }, [drag.post]);

  // The user moved the plan: its first load no longer follows the chat's week.
  const goTo = useCallback((date: Date) => {
    stopFollowing();
    onDayChange(dayStartOf(date));
  }, [onDayChange, stopFollowing]);

  const shift = useCallback((direction: -1 | 1) => {
    if (view === "day") {
      goTo(shiftCalendarPeriod(new Date(day), "day", direction));
      return;
    }
    stopFollowing();
    onWeekStartChange(weekBeside(weekStart, direction));
  }, [view, day, goTo, weekStart, onWeekStartChange, stopFollowing]);

  const changeView = useCallback((next: PlanViewMode) => {
    analytics.capture("studio_plan_view_changed", { view: next });
    onViewChange(next);
  }, [onViewChange]);

  // What a control that leaves the screen hands the focus to: the list (Try again),
  // the strip's day (a week's day heading, which opens Day).
  const listRef = useRef<HTMLDivElement>(null);
  const stripRef = useRef<HTMLDivElement>(null);
  const focusStrip = useRef(false);
  useEffect(() => {
    if (view !== "day" || !focusStrip.current) return;
    focusStrip.current = false;
    stripRef.current?.querySelector<HTMLButtonElement>("[aria-pressed=true]")?.focus();
  }, [view]);
  const openDay = useCallback((date: Date) => {
    focusStrip.current = true;
    goTo(date);
    changeView("day");
  }, [goTo, changeView]);

  const retry = (
    <Button
      variant="outline"
      size="sm"
      onClick={() => {
        loadAgain();
        listRef.current?.focus();
      }}
    >
      {formatMessage({ id: "studio.plan.retry", defaultMessage: "Try again" })}
    </Button>
  );

  // The filter keeps its channels while another week of the same chat loads.
  const scope = `${sessionId}|${accounts}`;
  const [known, setKnown] = useState<{ scope: string; accounts: StudioAccountRef[] } | null>(null);
  if (plan && known?.accounts !== plan.accounts) setKnown({ scope, accounts: plan.accounts });
  const shownAccounts = useMemo(
    () => plan?.accounts ?? (known?.scope === scope ? known.accounts : []), [plan, known, scope]);
  // A channel no longer in the plan filters nothing; one channel has no filter at all.
  const shownChannels = useMemo(
    () => (shownAccounts.length > 1 ? channels.filter((id) => shownAccounts.some((account) => account.id === id)) : []),
    [channels, shownAccounts]);
  // A card names every account its post goes to, those outside the plan too.
  const rowAccounts = useMemo(() => [...(plan?.accounts ?? []), ...(plan?.groupAccounts ?? [])], [plan]);
  const ownIds = useMemo(() => new Set((plan?.accounts ?? []).map((account) => account.id)), [plan]);
  const byDay = useMemo(
    () => (plan ? planDays(plan.items, rowAccounts, shownChannels, new Date(now), plan.groupItems) : null),
    [plan, rowAccounts, shownChannels, now]);
  const dayEntries = byDay?.get(dayKey(new Date(day))) ?? [];
  const onScreen = view === "day" ? dayEntries : daysOf(weekStart).flatMap((date) => byDay?.get(dayKey(date)) ?? []);
  const thisChat = onScreen.some((entry) => entry.type === "post" && entry.fromThisChat);

  usePlanReveal({ listRef, itemId: highlightedId, revealKey, ready: active && settled, shown: byDay });

  if (plan && plan.accounts.length === 0) {
    return (
      <>
        <p className="py-6 text-sm text-dim" data-testid="studio-plan-no-accounts">
          {!!plan.disconnected && <><PlanDisconnectedNote count={plan.disconnected} />{" "}</>}
          {needsAccount
            ? <Link href="/settings/channels" className="text-foreground underline underline-offset-4">
                {formatMessage({ id: "studio.plan.connect_account", defaultMessage: "Connect a channel to see its weekly plan." })}
              </Link>
            : formatMessage({ id: "studio.plan.no_accounts", defaultMessage: "Pick a channel in the composer to see its week." })}
        </p>
        {editor.modal}
      </>
    );
  }

  let body: ReactNode;
  if (!plan && failed) {
    body = (
      <div className="flex flex-col items-start gap-2 py-4" data-testid="studio-plan-error">
        <p className="text-sm text-dim">
          {formatMessage({ id: "studio.plan.load_failed", defaultMessage: "Couldn't load your plan. Try again in a moment." })}
        </p>
        {retry}
      </div>
    );
  } else if (!plan || !byDay) {
    body = <PlanSkeleton days={view === "day" ? 1 : 3} label={formatMessage({ id: "studio.plan.loading", defaultMessage: "Loading your plan…" })} />;
  } else {
    const actions: PlanEntryActions = readOnly ? {} : {
      drag,
      moving: mover.moving,
      openingId: editor.openingId,
      blockWrite,
      slotPosts,
      freeAt: (at) => freeAccountsAt(plan.items, at),
      onMove: (post, slot) => { void mover.move(post, slot); },
      onOpenItem: (item) => { if (!gate?.blockDraft()) void openItem(item); },
      onPickSlot: onPickSlot && ((at, channelIds) => {
        analytics.capture("studio_plan_slot_clicked", { action: "new_post", channel_count: channelIds.length, posts_offered: slotPosts?.length ?? 0 });
        onPickSlot(at, channelIds);
      }),
      onSchedulePost: onSchedulePost && ((postId, at) => {
        analytics.capture("studio_plan_slot_clicked", { action: "schedule_post", posts_offered: slotPosts?.length ?? 0 });
        onSchedulePost(postId, at);
      }),
    };
    body = view === "day" ? (
      <PlanDay
        day={day} past={new Date(day) < new Date(dayStartOf(new Date(now)))} entries={dayEntries}
        accounts={rowAccounts} ownIds={ownIds} channels={shownChannels} highlightedId={highlightedId} {...actions}
      />
    ) : (
      <PlanWeek
        // One per week: it opens scrolled to its day.
        key={planKey}
        weekStart={weekStart}
        byDay={byDay}
        accounts={rowAccounts}
        ownIds={ownIds}
        channels={shownChannels}
        now={now}
        day={day}
        highlightedId={highlightedId}
        onOpenDay={openDay}
        {...actions}
      />
    );
  }
  return (
    <>
      <div className="flex flex-col">
        {/* In place whatever the list shows — loading, a week that failed — and while it scrolls. */}
        <div className="sticky -top-4 z-10 -mx-4 -mt-4 flex flex-col gap-2 border-b border-line2 bg-panel px-4 pt-4 pb-2">
          <PlanControls
            view={view}
            onViewChange={changeView}
            weekStart={weekStart}
            day={day}
            onShift={shift}
            onGoTo={goTo}
            accounts={shownAccounts}
            channels={shownChannels}
            onChannelsChange={onChannelsChange}
            thisChat={thisChat}
          />
          {view === "day" && (
            <div ref={stripRef}>
              <PlanDayStrip weekStart={weekStart} byDay={byDay} now={now} day={day} onOpenDay={goTo} />
            </div>
          )}
        </div>
        {failed && plan && (
          <div className="flex items-center gap-2 pt-3 text-sm text-wait-text" data-testid="studio-plan-refresh-error">
            <span>{formatMessage({ id: "studio.plan.refresh_failed", defaultMessage: "Couldn't refresh your plan. It may be out of date." })}</span>
            {retry}
          </div>
        )}
        {plan && <PlanNotes plan={plan} channels={shownChannels} />}
        <div ref={listRef} tabIndex={-1} className="outline-none">{body}</div>
      </div>
      {editor.modal}
    </>
  );
}

/** The list while its week loads: its days' own shapes, no words (they are read out). */
function PlanSkeleton({ days, label }: { days: number; label: string }) {
  const bar = "animate-pulse rounded bg-foreground/[0.06] motion-reduce:animate-none";
  return (
    <div role="status" data-testid="studio-plan-loading">
      <span className="sr-only">{label}</span>
      <div aria-hidden className="space-y-6 pt-4">
        {Array.from({ length: days }, (_, day) => (
          <div key={day}>
            <div className="mb-3 border-b border-line2 pb-2"><div className={cn(bar, "h-6 w-40")} /></div>
            <PostRowBox>
              {[0, 1].map((row) => (
                <div key={row} className="flex min-h-11 items-center gap-2.5 bg-background px-3">
                  <div className={cn(bar, "size-6 rounded-full")} />
                  <div className={cn(bar, "h-3 w-14")} />
                  <div className={cn(bar, "h-3 flex-1")} />
                </div>
              ))}
            </PostRowBox>
          </div>
        ))}
      </div>
    </div>
  );
}
