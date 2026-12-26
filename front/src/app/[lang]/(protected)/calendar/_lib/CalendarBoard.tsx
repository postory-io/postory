// front/src/app/[lang]/(protected)/calendar/_lib/CalendarBoard.tsx
"use client";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { format, isSameDay } from "date-fns";

import { cn } from "@/lib/utils";
import { AddFab } from "@/components/calendar/AddFab";
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/PublishTaskProvider";
import { onPostChanged } from "@/lib/postChanged";
import { CalendarViews } from "@/components/calendar/CalendarViews";
import { CalendarFilterEmpty } from "@/components/calendar/CalendarFilterEmpty";
import type { StatusCounts } from "@/components/calendar/statusFilter";
import type { CalendarView } from "@/components/calendar/viewTypes";
import { listScheduledPosts } from "@/services/scheduled-posts";
import { HeldConnectionsProvider } from "@/components/calendar/heldConnections";
import { ConnectTelegramBanner } from "@/components/calendar/ConnectTelegramBanner";
import { ConnectAccountsModal } from "@/components/connectors/ConnectAccountsModal";
import { useAccessState } from "@/hooks/useAccessState";
import { useCalendarGate } from "@/contexts/CalendarGateContext";
import { CalendarCardsProvider } from "@/components/calendar/calendarCardsContext";

import { CalendarHeader } from "./CalendarHeader";
import { CalendarPostModals } from "./CalendarPostModals";
import { useCalendarPostComposer } from "./useCalendarPostComposer";
import type { CalendarPageState } from "./useCalendarPageState";
import { useCalendarKeyboard } from "./useCalendarKeyboard";
import { useCalendarFocus } from "./useCalendarFocus";
import { useGatedOpeners } from "./useGatedOpeners";
import { scopeOf } from "./types";

interface CalendarBoardProps {
  state: CalendarPageState;
  /** The page's Calendar | List toggle, the top bar's end. */
  modeToggle: ReactNode;
}

/**
 * The Calendar page's calendar mode: the Day / Week / Month views, with
 * their controls row, banners and modals. The list mode is
 * `list/PostsListMode`; `page.tsx` picks one.
 */
export function CalendarBoard({ state, modeToggle }: CalendarBoardProps) {
  // Read-only gate: on plans without the content_calendar feature (Free, or a
  // downgraded account) the calendar stays viewable but every write opens the
  // upgrade dialog. `blockWrite()` returns true (and pops the dialog) when locked.
  const { blockDraft } = useCalendarGate();
  const { isReadOnly: draftsOnly } = useAccessState();
  const {
    calendarView: view,
    setView,
    deepLinkDate,
    deepLinkView,
    addressNamesView,
    replaceView,
    setPeriodDate,
    connectors,
    connectorsLoading,
    connectorsError,
    refreshConnectors,
    filterConnectionId,
    upcomingReloadKey,
    bumpUpcoming,
    labelIds, setLabelIds,
    statusFilter, setStatusFilter,
    handleSelectConnector,
  } = state;

  const hasConnectors = connectors.length > 0;
  // The day the address names (/calendar?date=YYYY-MM-DD): a link from the
  // home week strip or a reminder, or the period the user stepped to before a
  // reload (F7: a reload landed on the current week). The board opens on it,
  // and takes in a later link to a day (a reminder clicked on this page: a
  // ?date= with no ?view=) during render — React 19's adjust-on-change. Its
  // own writes (below) go to an address that names its view, so they are
  // never taken back in, however late the address catches up.
  const [currentDate, setCurrentDate] = useState<Date>(() => parseDateKey(deepLinkDate) ?? new Date());
  const [takenDateKey, setTakenDateKey] = useState(deepLinkDate);
  // Each link taken in, so its view is named in the address once (below).
  const [linkSeq, setLinkSeq] = useState(() => (parseDateKey(deepLinkDate) ? 1 : 0));
  if (deepLinkDate !== takenDateKey) {
    setTakenDateKey(deepLinkDate);
    const day = parseDateKey(deepLinkDate);
    if (day && !addressNamesView) {
      setCurrentDate(day);
      setLinkSeq((n) => n + 1);
    }
  }

  // The status filter (page state: `?status=`, remembered) drives whichever
  // view is mounted; the view reports each filter's count for the header.
  const [statusCounts, setStatusCounts] = useState<StatusCounts | null>(null);

  const scope = scopeOf(filterConnectionId);
  // A status, channel or tag filter hides every post on screen: the line under
  // the controls row says so — sticky, so a week opened at
  // its working hours still shows it. The counts are the cells' on screen.
  const filterHidesAll =
    statusCounts !== null &&
    statusCounts[statusFilter] === 0 &&
    (statusFilter !== "all" || scope !== "all" || labelIds.length > 0);

  // Page-level post compose/edit modals, shared by the calendar views and the
  // floating FAB. Reload routes through bumpUpcoming (CalendarViews' reloadKey).
  const composer = useCalendarPostComposer({ filterConnectionId, onPostGone: bumpUpcoming });

  useEffect(() => {
    const handleBatchFinished = () => bumpUpcoming();
    window.addEventListener(PUBLISH_BATCH_FINISHED_EVENT, handleBatchFinished);
    return () => window.removeEventListener(PUBLISH_BATCH_FINISHED_EVENT, handleBatchFinished);
  }, [bumpUpcoming]);
  // A post changed in a chat, another tab or the post window.
  useEffect(() => onPostChanged(() => bumpUpcoming()), [bumpUpcoming]);

  const {
    connectModalOpen,
    setConnectModalOpen,
    gatedComposePost,
    gatedEditPost,
    gatedEditPostById,
  } = useGatedOpeners({
    blockDraft,
    draftsOnly,
    hasConnectors,
    connectorsLoading,
    connectorsError,
    refreshConnectors,
    composer,
  });

  // A `?focus=` link (the chat card's status): its post's day, its card in view.
  const focusedPostId = useCalendarFocus({
    statusFilter, setStatusFilter, filterConnectionId, handleSelectConnector, labelIds, setLabelIds, setCurrentDate,
  });

  // The label filter, the opener a card's Duplicate uses and the focused post, for every view.
  const cardsContext = useMemo(
    () => ({ labelIds, setLabelIds, openPostById: gatedEditPostById, focusedPostId }),
    [labelIds, setLabelIds, gatedEditPostById, focusedPostId],
  );

  const handleViewChange = useCallback((v: CalendarView) => setView(v), [setView]);

  const goToday = useCallback(() => setCurrentDate(new Date()), []);
  useCalendarKeyboard({ setView, onToday: goToday });

  // A link to a day opens it in Day — or in the view the link names
  // (?view=week&date=…) — and the address says so, ?date= kept, no history
  // entry: a reload stays there, Back leaves the page.
  const namedLinkSeq = useRef(0);
  useEffect(() => {
    if (linkSeq === namedLinkSeq.current) return;
    namedLinkSeq.current = linkSeq;
    replaceView(deepLinkView);
  }, [linkSeq, deepLinkView, replaceView]);

  // The address keeps the period on screen: ‹ ›, a view's own day pick and a
  // view switch write its day into ?date=, so a reload stays on it; Today (or
  // a step back to today) drops it, and a bare /calendar is the current period.
  useEffect(() => {
    setPeriodDate(isSameDay(currentDate, new Date()) ? null : format(currentDate, "yyyy-MM-dd"));
  }, [currentDate, setPeriodDate]);
  // Back / Forward to a view switch: the board shows the period that entry names.
  useEffect(() => {
    const onPop = () => {
      const day = parseDateKey(new URLSearchParams(window.location.search).get("date")) ?? new Date();
      setCurrentDate((shown) => (isSameDay(shown, day) ? shown : day));
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  // Whether the user has anything scheduled: the Telegram nudge below waits
  // for it. null while the first read is in flight. (An empty calendar shows
  // just the grid, its cells' Add post and the FAB — the "Plan your growth"
  // banner is gone.)
  const [hasAnyScheduledPosts, setHasAnyScheduledPosts] = useState<boolean | null>(null);
  useEffect(() => {
    let cancelled = false;
    listScheduledPosts({ limit: 1, ...(filterConnectionId ? { connectionId: filterConnectionId } : {}) })
      .then((r) => {
        if (!cancelled) setHasAnyScheduledPosts((r.total ?? 0) > 0);
      })
      .catch(() => {
        // On failure the nudge stays off and the views stop holding for it.
        if (!cancelled) setHasAnyScheduledPosts(false);
      });
    return () => {
      cancelled = true;
    };
  }, [filterConnectionId, upcomingReloadKey]);

  const hasCalendarContent = hasAnyScheduledPosts === true;

  // The Telegram nudge is about being notified, so it only makes sense once
  // there is something to be notified about.
  const showTelegramBanner =
    hasConnectors && hasCalendarContent && !connectorsLoading;

  // The banners mount above the grid when their reads answer: shown after the
  // grid painted, they would push it down under the user's eye (CLS 0.04 at
  // 1440, 0.2 at 390). So the views keep their loader until the
  // banners are decided, and draw them at their own top with the first grid:
  // the box below the controls never moves. The Telegram status is read from
  // the page's mount; a read that hangs holds at most HOLD_CAP_MS.
  const [telegramSettled, setTelegramSettled] = useState(false);
  const settleTelegram = useCallback(() => setTelegramSettled(true), []);
  useEffect(() => {
    const timer = window.setTimeout(settleTelegram, HOLD_CAP_MS);
    return () => window.clearTimeout(timer);
  }, [settleTelegram]);
  const bannersPending =
    connectorsLoading || hasAnyScheduledPosts === null || (showTelegramBanner && !telegramSettled);

  // The month fills the card's height (its grid stretches to it). Week and day
  // run as tall as their rows and scroll in <main>: bounded to the card,
  // they would end at its bottom and their sticky rows with it.
  const fullHeight = view === "month";

  return (
    // Post cards read the roster from here to say "Held" instead of showing a
    // paused/suspended account's row as normally scheduled.
    <HeldConnectionsProvider connectors={connectors}>
    <CalendarCardsProvider value={cardsContext}>
    <div
      className={cn(
        // pb-28 below md: the fixed FAB (48px + 24px inset) never covers the last row or an empty card.
        "w-full px-4 flex flex-col gap-2 md:gap-2 pb-28 md:pb-20",
        // A pending view fills the remaining shell space; the FAB's bottom
        // reserve is only needed once there are rows to scroll behind it.
        "has-[[data-calendar-loading]]:flex-1 has-[[data-calendar-loading]]:min-h-0 has-[[data-calendar-loading]]:pb-0",
        // From md the month grid runs to the card's bottom with the side padding
        // alone: the FAB floats over its last cell, as it does
        // over a week's rows. Its rows grow to fill it (CalendarMonthView).
        // A phone held sideways has no height to share: the month keeps its own and the page scrolls.
        fullHeight ? "flex-1 min-h-0 md:pb-4 short:flex-none short:pb-20" : ""
      )}
    >
      <CalendarHeader
        view={view}
        onViewChange={handleViewChange}
        modeToggle={modeToggle}
        currentDate={currentDate}
        onCurrentDateChange={setCurrentDate}
        statusFilter={statusFilter}
        onStatusFilterChange={setStatusFilter}
        statusCounts={statusCounts}
        below={filterHidesAll ? (
          <div className="pb-2">
            <CalendarFilterEmpty
              onClear={() => {
                setStatusFilter("all");
                setLabelIds([]);
                handleSelectConnector(null);
              }}
            />
          </div>
        ) : undefined}
      />

      <div
        className={cn(
          "w-full",
          view === "month" && "flex-1 min-h-0 flex flex-col",
          // A pending view fills the card, as the root does.
          "has-[[data-calendar-loading]]:flex has-[[data-calendar-loading]]:flex-1 has-[[data-calendar-loading]]:min-h-0 has-[[data-calendar-loading]]:flex-col"
        )}
      >
        <CalendarViews
          scope={scope}
          reloadKey={upcomingReloadKey}
          view={view}
          onViewChange={handleViewChange}
          onAddPostAt={(date, time, slot) => gatedComposePost(date, time, slot)}
          onEditPost={gatedEditPost}
          currentDate={currentDate}
          onCurrentDateChange={setCurrentDate}
          statusFilter={statusFilter}
          onStatusCounts={setStatusCounts}
          holdLoading={bannersPending}
          aboveGrid={(gridShown) => (
            <ConnectTelegramBanner active={gridShown && showTelegramBanner} onSettled={settleTelegram} />
          )}
        />
      </div>

      {/* Deliberately NOT disabled while locked. A disabled FAB carries
          `disabled:pointer-events-none`, so it cannot fire a tooltip either —
          a locked user just gets a greyed button that never explains itself,
          on the single most prominent write affordance on the page. The
          handlers already wall via blockDraft(), which is the whole upsell: the
          calendar benefits dialog. Every other write affordance in this
          file routes there too; leaving this one dead was the odd one out. */}
      <AddFab onNewPost={() => gatedComposePost()} />

      <CalendarPostModals
        composer={composer}
        connectors={connectors}
        onChanged={bumpUpcoming}
      />

      <ConnectAccountsModal
        open={connectModalOpen}
        onOpenChange={setConnectModalOpen}
        goToChannels={false}
        entryPoint="planner_add_account"
        onConnected={refreshConnectors}
      />

    </div>
    </CalendarCardsProvider>
    </HeldConnectionsProvider>
  );
}

/** A YYYY-MM-DD address day as a local date; null when absent or not a real day. */
function parseDateKey(key: string | null): Date | null {
  const [y, m, d] = (key ?? "").split("-").map(Number);
  if (!y || !m || !d) return null;
  const day = new Date(y, m - 1, d);
  return day.getMonth() === m - 1 && day.getDate() === d ? day : null;
}

/** The longest the views wait for the Telegram banner's status read. */
const HOLD_CAP_MS = 2500;
