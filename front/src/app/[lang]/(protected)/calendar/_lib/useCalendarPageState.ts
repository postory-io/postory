// front/src/app/[lang]/(protected)/calendar/_lib/useCalendarPageState.ts
"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";

import { listConnectors } from "@/services/connectors";
import { ensureNetworksLoaded } from "@/contexts/NetworksContext";
import { isAvailableNetwork } from "@/lib/networkLimits";
import { setCalendarSelectedConnection } from "@/components/calendar/useCalendarSelectedConnection";
import { STORAGE_KEYS } from "@/lib/storageKeys";
import { safeLocalStorage } from "@/lib/safeStorage";
import type { ConnectorResponse } from "@/types/connector";
import { reportCalendarError } from "@/lib/reportCalendarError";
import { parseLabelParam } from "@/components/calendar/calendarCardsContext";
import { postsListUrl } from "@/lib/postsListUrl";
import type { CalendarView } from "@/components/calendar/viewTypes";
import {
  isRememberedStatus,
  parseStatusFilter,
  readRememberedStatus,
  rememberStatus,
  type CalendarStatusFilter,
} from "@/components/calendar/statusFilter";

import { URL_TO_VIEW, VIEW_TO_URL, type CalendarPageMode, type CalendarPageView } from "./types";

const LS_KEY = STORAGE_KEYS.calendarSelectedConnection;
const LS_VIEW_KEY = STORAGE_KEYS.calendarView;
const LS_MODE_KEY = STORAGE_KEYS.calendarMode;
/** The calendar view a visit opens with no ?view= and nothing remembered. */
const DEFAULT_VIEW: CalendarView = "week";

// The views the row's Day | Week | Month switch offers, each remembered.
function isRememberableView(v: string): v is CalendarView {
  return v === "day" || v === "week" || v === "month";
}

/** What a paramless /calendar opens: the last mode, and the last calendar view. */
interface Remembered {
  mode: CalendarPageMode;
  view: CalendarView | null;
}

function readRemembered(): Remembered {
  const saved = safeLocalStorage.getItem(LS_VIEW_KEY);
  // An "agenda" remembered by an older build was the retired List view: the list mode now.
  const listMode = safeLocalStorage.getItem(LS_MODE_KEY) === "list" || saved === "agenda";
  // A "today" remembered by an older build was the retired Today agenda: the
  // Day view, which opens on today (the effect below rewrites it).
  const view = saved === "today" ? "day" : saved && isRememberableView(saved) ? saved : null;
  return { mode: listMode ? "list" : "calendar", view };
}

/**
 * The remembered account filter: an account id, or null for All channels. An
 * older build's "none" (posts with no account, a filter retired with the
 * Channels panel, those posts show under All channels)
 * reads as All channels, and is dropped.
 */
function readFilter(): string | null {
  const stored = safeLocalStorage.getItem(LS_KEY);
  if (stored !== "none") return stored;
  safeLocalStorage.removeItem(LS_KEY);
  return null;
}

/**
 * The remembered status filter. An older build's "Show drafts" off ("0") had
 * no filter of its own — every status but drafts: it opens All, which hides
 * nothing (a failure, a post that went out), and the old key goes.
 */
function readStatusFilter(): CalendarStatusFilter {
  if (safeLocalStorage.getItem(STORAGE_KEYS.calendarShowDrafts) !== null) {
    safeLocalStorage.removeItem(STORAGE_KEYS.calendarShowDrafts);
  }
  return readRememberedStatus();
}

export interface CalendarPageState {
  // URL state
  view: CalendarPageView;
  /** "list" while the posts list shows (`view` is "posts"), else "calendar". */
  mode: CalendarPageMode;
  /** The calendar view the toggle's Calendar half opens: the open one, else the last one. */
  calendarView: CalendarView;
  setView: (v: CalendarPageView) => void;
  /** The Calendar | List toggle: the list, or back to `calendarView`. */
  setMode: (mode: CalendarPageMode) => void;
  /**
   * The day the address names: /calendar?date=YYYY-MM-DD — a link from the
   * home week strip or a reminder, or the period the user stepped to (kept so
   * a reload stays on it).
   */
  deepLinkDate: string | null;
  /** The view a date deep link opens: the link's own ?view= (week, month), else Day. */
  deepLinkView: CalendarView;
  /** The address names a calendar view (?view=day|week|month): a ?date= without one is a link to a day. */
  addressNamesView: boolean;
  /** Name a calendar view in the address, adding no history entry; ?date= is kept. */
  replaceView: (v: CalendarView) => void;
  /** Write the shown period's day into ?date= (YYYY-MM-DD), or drop it (null: today). */
  setPeriodDate: (dateKey: string | null) => void;

  // Connectors
  connectors: ConnectorResponse[];
  connectorsLoading: boolean;
  /** The last read of the accounts failed: an empty `connectors` is "not known", not "none". */
  connectorsError: boolean;
  refreshConnectors: () => Promise<ConnectorResponse[] | null>;

  // Filter / selected connection — one for both modes
  filterConnectionId: string | null;
  handleSelectConnector: (id: string | null) => void;

  // Label filter: /calendar?labels=<id>,<id> (any of them); kept across views.
  labelIds: string[];
  setLabelIds: (ids: string[]) => void;

  /** The status filter of both modes (the List's tab, the Calendar's filter):
   *  `?status=`, else the remembered one, else All. */
  statusFilter: CalendarStatusFilter;
  setStatusFilter: (s: CalendarStatusFilter) => void;
  /** Remember a pick without touching the address (the List pushes its own). */
  rememberStatusFilter: (s: CalendarStatusFilter) => void;

  // Reload key for the calendar panes
  upcomingReloadKey: number;
  bumpUpcoming: () => void;
}

export function useCalendarPageState(): CalendarPageState {
  const searchParams = useSearchParams();
  const rawView = searchParams.get("view") ?? "";
  // The retired History is the list's Published tab (the effect below rewrites the URL).
  const urlView: CalendarPageView | undefined = rawView === "history" ? "posts" : URL_TO_VIEW[rawView];

  // Last mode and calendar view, restored from localStorage. Used only when the
  // URL has no explicit ?view=, e.g. landing from the sidebar link or a
  // notification. Read in the initializer (not an effect) so the whole calendar
  // request wave keys on the final view on the FIRST render.
  const [remembered, setRemembered] = useState<Remembered>(readRemembered);

  // Migrate what older builds stored for a paramless visit: the retired Today
  // agenda → Day; the retired List view ("agenda") → the list mode.
  useEffect(() => {
    const saved = safeLocalStorage.getItem(LS_VIEW_KEY);
    if (saved === "today") safeLocalStorage.setItem(LS_VIEW_KEY, "day");
    if (saved === "agenda") {
      safeLocalStorage.removeItem(LS_VIEW_KEY);
      safeLocalStorage.setItem(LS_MODE_KEY, "list");
    }
  }, []);

  // Old History links (?view=history) open the Published tab under its own URL;
  // old Today links (?view=today) the Day view, which they now are.
  useEffect(() => {
    if (rawView === "history") window.history.replaceState(null, "", postsListUrl({ status: "published" }));
    if (rawView === "today") {
      const sp = new URLSearchParams(window.location.search);
      sp.set("view", VIEW_TO_URL.day);
      window.history.replaceState(null, "", `/calendar?${sp.toString()}`);
    }
  }, [rawView]);

  // Resolution order: an explicit ?view= always wins, then the remembered
  // mode and tab, then Week as the first-visit default (a first
  // visit opens the week; a tab the user picks later is remembered and wins).
  // A day deep link (?date=, no ?view=) is the calendar's whatever mode was last.
  const listFirst = remembered.mode === "list" && !searchParams.get("date");
  const view: CalendarPageView = urlView ?? (listFirst ? "posts" : remembered.view ?? DEFAULT_VIEW);
  const mode: CalendarPageMode = view === "posts" ? "list" : "calendar";
  const calendarView: CalendarView = view === "posts" ? remembered.view ?? DEFAULT_VIEW : view;

  // Deep-link day from the home week strip or a reminder notification. It opens
  // Day, unless the link names a calendar view of its own (?view=week&date=…).
  const deepLinkDate = searchParams.get("date");
  const addressNamesView = !!urlView && urlView !== "posts";
  const deepLinkView: CalendarView = urlView && urlView !== "posts" ? urlView : "day";

  // One status for both modes: the List's tab is the Calendar's filter, the
  // Archive (`?status=archived`) too.
  const [rememberedStatus, setRememberedStatus] = useState<CalendarStatusFilter>(readStatusFilter);
  const urlStatus = parseStatusFilter(searchParams.get("status"));
  const statusFilter: CalendarStatusFilter = urlStatus ?? rememberedStatus;
  // A link's filter is remembered as the user's own pick would be — on disk
  // and in memory, but never the Archive: a later visit with no ?status=
  // opens on the last other pick. Only when the URL's value
  // itself changes: a pick of All drops ?status= a render after it set the
  // memory, and comparing against the memory then wrote the old value back.
  const [syncedUrlStatus, setSyncedUrlStatus] = useState<CalendarStatusFilter | null>(null);
  if (urlStatus !== syncedUrlStatus) {
    setSyncedUrlStatus(urlStatus);
    if (urlStatus && isRememberedStatus(urlStatus)) setRememberedStatus(urlStatus);
  }
  useEffect(() => {
    if (urlStatus) rememberStatus(urlStatus);
  }, [urlStatus]);

  // A /calendar with no (or an unknown) ?view= opened the remembered mode: write
  // that view into the address, so it says what shows — replace, no history
  // entry, every other param kept. A day deep link is left alone: the board
  // names its Day in the address itself (?view=day&date=…).
  useEffect(() => {
    if (urlView || rawView === "history" || deepLinkDate) return;
    const sp = new URLSearchParams(searchParams.toString());
    if (statusFilter !== "all" && !sp.get("status")) sp.set("status", statusFilter);
    if (view === "posts") {
      window.history.replaceState(null, "", postsListUrl(sp));
      return;
    }
    sp.delete("view");
    const rest = sp.toString();
    window.history.replaceState(null, "", `/calendar?view=${VIEW_TO_URL[view]}${rest ? `&${rest}` : ""}`);
  }, [urlView, rawView, deepLinkDate, searchParams, view, statusFilter]);

  // The toolbar's label filter. Memoised on the raw param so every fetch that
  // depends on it sees one array per filter, not a new one per render.
  const rawLabels = searchParams.get("labels");
  const labelIds = useMemo(() => parseLabelParam(rawLabels), [rawLabels]);

  // Persist the mode of every explicit ?view=, and the calendar view when it is
  // one the view select offers.
  useEffect(() => {
    if (!urlView) return;
    if (urlView === "posts") {
      setRemembered((r) => ({ ...r, mode: "list" }));
      safeLocalStorage.setItem(LS_MODE_KEY, "list");
      return;
    }
    const rememberable = isRememberableView(urlView) ? urlView : null;
    setRemembered((r) => ({ mode: "calendar", view: rememberable ?? r.view }));
    safeLocalStorage.removeItem(LS_MODE_KEY);
    if (rememberable) safeLocalStorage.setItem(LS_VIEW_KEY, rememberable);
  }, [urlView]);

  const buildCalendarUrl = useCallback(
    (nextView: CalendarPageView) => {
      const params = new URLSearchParams();
      // Every view sets an explicit ?view= so the URL always reflects (and the
      // persist effect can remember) the active tab. A paramless /calendar is
      // reserved for external entry links, which resolve to the remembered tab.
      params.set("view", VIEW_TO_URL[nextView]);
      // A calendar view keeps the day the address names: Week → Month stays
      // on the period the user was looking at, and a reload on it too.
      const date = new URLSearchParams(window.location.search).get("date");
      if (nextView !== "posts" && date) params.set("date", date);
      if (labelIds.length) params.set("labels", labelIds.join(","));
      // One status in both modes: Calendar ↔ List keeps it, the Archive too.
      if (statusFilter !== "all") params.set("status", statusFilter);
      return `/calendar?${params.toString()}`;
    },
    [labelIds, statusFilter]
  );
  // Remembered for a visit with no ?status= (the Archive never: `rememberStatus`).
  const rememberStatusFilter = useCallback((s: CalendarStatusFilter) => {
    if (!isRememberedStatus(s)) return;
    setRememberedStatus(s);
    rememberStatus(s);
  }, []);
  // Replace, not push, like the labels.
  const setStatusFilter = useCallback((s: CalendarStatusFilter) => {
    const params = new URLSearchParams(window.location.search);
    if (s === "all") params.delete("status");
    else params.set("status", s);
    const query = params.toString();
    window.history.replaceState(null, "", `/calendar${query ? `?${query}` : ""}`);
    rememberStatusFilter(s);
  }, [rememberStatusFilter]);
  // Replace, not push: a filter change is not a place to go back to.
  const setLabelIds = useCallback((ids: string[]) => {
    const params = new URLSearchParams(window.location.search);
    if (ids.length) params.set("labels", ids.join(","));
    else params.delete("labels");
    const query = params.toString();
    window.history.replaceState(null, "", `/calendar${query ? `?${query}` : ""}`);
  }, []);

  const setView = useCallback(
    (v: CalendarPageView) => {
      window.history.pushState(null, "", buildCalendarUrl(v));
    },
    [buildCalendarUrl]
  );
  const setMode = useCallback(
    (next: CalendarPageMode) => setView(next === "list" ? "posts" : calendarView),
    [setView, calendarView]
  );
  const replaceView = useCallback(
    (v: CalendarView) => {
      window.history.replaceState(null, "", buildCalendarUrl(v));
    },
    [buildCalendarUrl]
  );
  // Replace, not push: a step of ‹ › is not a place to go back to.
  const setPeriodDate = useCallback((dateKey: string | null) => {
    const params = new URLSearchParams(window.location.search);
    if ((params.get("date") ?? null) === dateKey) return;
    if (dateKey) params.set("date", dateKey);
    else params.delete("date");
    const query = params.toString();
    window.history.replaceState(null, "", `/calendar${query ? `?${query}` : ""}`);
  }, []);

  const [connectors, setConnectors] = useState<ConnectorResponse[]>([]);
  const [connectorsLoading, setConnectorsLoading] = useState(true);
  const [connectorsError, setConnectorsError] = useState(false);
  // Persisted account filter, read in the initializer so render 1 already has the
  // real scope (see `remembered` above).
  const [filterConnectionId, setFilterConnectionId] = useState<string | null>(readFilter);
  const [upcomingReloadKey, setUpcomingReloadKey] = useState(0);

  // Latest filter id for race-safe response validation in async callbacks.
  const filterRef = useRef<string | null>(filterConnectionId);
  filterRef.current = filterConnectionId;

  // Validate the saved filter against the LATEST one (filterRef), so a stale
  // closure can't clobber a newer user selection.
  const checkFilter = useCallback((list: ConnectorResponse[]) => {
    const current = filterRef.current;
    // Reset a stored account that is no longer connected.
    if (current !== null && !list.some((c) => c.id === current)) {
      setFilterConnectionId(null);
      setCalendarSelectedConnection(null);
      return;
    }
    // The only account is every account: a filter on it (older builds set it on a first visit) only makes an
    // empty calendar say that filters hide its posts, and hides the next account connected. The composer ticks
    // the only account by itself.
    if (current !== null && list.length === 1) {
      setFilterConnectionId(null);
      setCalendarSelectedConnection(null);
    }
  }, []);
  // The filter still waits for the check a failed read could not make.
  const filterUncheckedRef = useRef(false);

  const refreshConnectors = useCallback(() => {
    // The catalog first: an account on a network the user may not use (a
    // preview network after their access ended) is not one of their channels.
    return Promise.all([listConnectors({ includePaused: true }), ensureNetworksLoaded().catch(() => {})])
      .then(([r]) => {
        const list = (r.connectors ?? []).filter((c) => isAvailableNetwork(c.platform));
        setConnectors(list);
        setConnectorsError(false);
        if (filterUncheckedRef.current) checkFilter(list);
        filterUncheckedRef.current = false;
        return list;
      })
      .catch((e) => {
        reportCalendarError("load connectors", e);
        // Signal failure (null) rather than an empty list: a transient fetch
        // error must NOT be mistaken for "user has no accounts", which would
        // wipe the persisted account filter in the init reconciliation below.
        setConnectorsError(true);
        return null;
      });
  }, [checkFilter]);

  // Initial connector load: a saved filter is checked against it.
  useEffect(() => {
    let cancelled = false;
    refreshConnectors()
      .then((list) => {
        if (cancelled) return;
        // Fetch failed → leave filter intact until a read succeeds.
        if (list === null) filterUncheckedRef.current = true;
        else checkFilter(list);
      })
      .finally(() => {
        if (!cancelled) setConnectorsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshConnectors, checkFilter]);

  const handleSelectConnector = useCallback((id: string | null) => {
    setFilterConnectionId(id);
    setCalendarSelectedConnection(id);
  }, []);

  const bumpUpcoming = useCallback(() => setUpcomingReloadKey((k) => k + 1), []);

  return {
    view,
    mode,
    calendarView,
    setView,
    setMode,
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
    handleSelectConnector,
    labelIds,
    setLabelIds,
    statusFilter,
    setStatusFilter,
    rememberStatusFilter,
    upcomingReloadKey,
    bumpUpcoming,
  };
}
