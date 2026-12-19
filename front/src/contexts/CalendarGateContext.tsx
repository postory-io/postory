"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  CREDITS_SPENT_EVENT,
  creditBalanceDetails,
  getUsage,
  type CreditBalance,
  type CreditBalanceDetails,
} from "@/services/usage";
import { useIntl } from "react-intl";

import { notifyLimitError, type LimitErrorDetail } from "@/services/api";
import { captureBillingError } from "@/lib/billingTelemetry";
import { useAuth } from "@/hooks/useAuth";
import { useAccessState } from "@/hooks/useAccessState";
import { MAX_ACTIVE_POLL_MS } from "@/hooks/useAccountDataRun";
import { defaultAccountDataApi } from "@/services/accountData";
import { isRunActive } from "@/types/accountData";
import { cloudLines } from "@/lib/cloudLines";

/**
 * Gates the content calendar to read-only for an account without the
 * `content_calendar` feature. Everything stays viewable; every
 * write must call `blockWrite()` first — when locked it opens the edition's
 * dialog and returns `true` so the caller aborts before mutating anything.
 *
 * `locked` is derived from the existing `/api/usage/me` snapshot, mirroring the
 * backend `has_feature`: an account the server does not gate reports
 * `enforcement_enabled=false` (or no snapshot comes), so it is never locked.
 *
 * In view mode (`useAccessState`) `blockWrite()` opens the edition's dialog.
 * Drafts stay open there, so what only writes or removes one asks `blockDraft()`.
 */
interface CalendarGateContextValue {
  /** True when the calendar is read-only for this user. */
  locked: boolean;
  /** Spendable plan + extra credits. Null until the usage probe succeeds. */
  creditBalance: CreditBalance | null;
  /**
   * The credit state is settled: the first probe answered (or failed), or there
   * is none to make (signed out, unverified). A surface whose layout depends on
   * the balance waits for it instead of moving when it lands.
   */
  creditsKnown: boolean;
  /** Refresh the shared usage snapshot after a balance-changing action. */
  refreshUsage: () => Promise<void>;
  /** Follow a run's credit settlement even after its starting surface unmounts. */
  trackSettlement: (connectionId: string, runId: string) => void;
  /**
   * Call at the top of any write handler. When locked, opens the upgrade
   * dialog and returns `true` (caller must `return`); otherwise returns
   * `false`. Returns `false` while usage is still loading (don't block).
   */
  blockWrite: () => boolean;
  /** The same for an act view mode keeps: writing, copying or removing a draft. */
  blockDraft: () => boolean;
}

const CalendarGateContext = createContext<CalendarGateContextValue | null>(null);

const FEATURE = "content_calendar";
const SETTLEMENT_POLL_MS = 20_000;
/** At most one return-to-tab usage re-read per this window. */
const RETURN_REFRESH_MIN_MS = 30_000;

interface TrackedSettlement {
  connectionId: string;
  runId: string;
  visibleMs: number;
  visibleSince: number | null;
}

function tabHidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}

export function CalendarGateProvider({ children }: { children: ReactNode }) {
  const { isAuthenticated, user } = useAuth();
  const { planFirst } = useAccessState();
  const [locked, setLocked] = useState(false);
  const [plan, setPlan] = useState<string | undefined>(undefined);
  const [creditDetails, setCreditDetails] = useState<CreditBalanceDetails | null>(null);
  const creditBalance = creditDetails?.available ?? null;
  const [probed, setProbed] = useState(false);
  // Drops an older response if a plan switch or an explicit refresh overtakes it.
  const usageRequest = useRef(0);
  // When the last usage read started — throttles the return-to-tab re-read.
  const lastUsageReadAt = useRef(0);
  const settlements = useRef(new Map<string, TrackedSettlement>());
  const [settlementVersion, setSettlementVersion] = useState(0);

  // Re-probe whenever the user's plan changes (e.g. an in-session upgrade), so
  // the calendar unlocks immediately after payment without a full page reload.
  const userPlan = user?.plan;
  // /api/usage/me needs a verified email: an unverified user would only get a 401.
  const canProbe = isAuthenticated && user?.is_email_verified === true;

  const refreshUsage = useCallback(async () => {
    if (!canProbe) return;
    const request = ++usageRequest.current;
    lastUsageReadAt.current = Date.now();
    try {
      const usage = await getUsage();
      if (request !== usageRequest.current) return;
      setPlan(usage.plan.slug);
      setCreditDetails(creditBalanceDetails(usage));
      setLocked(
        usage.enforcement_enabled && !usage.plan.feature_flags[FEATURE]
      );
      setProbed(true);
    } catch (e) {
      // On failure default to NOT locked — never block a paying user because
      // the usage probe failed; the server still 403s its gated write routes.
      // Capture it so an app-wide usage-endpoint outage isn't invisible
      // (filterable by failure_kind — this probe runs on every page load).
      captureBillingError("usage_gate_probe", e, {
        failure_kind: "usage_gate_probe_failed",
      });
      if (request === usageRequest.current) {
        setLocked(false);
        setCreditDetails(null);
        setProbed(true);
      }
    }
  }, [canProbe]);

  const trackSettlement = useCallback((connectionId: string, runId: string) => {
    if (!isAuthenticated || settlements.current.has(runId)) return;
    settlements.current.set(runId, {
      connectionId,
      runId,
      visibleMs: 0,
      visibleSince: tabHidden() ? null : Date.now(),
    });
    setSettlementVersion((version) => version + 1);
  }, [isAuthenticated]);

  useEffect(() => {
    if (!isAuthenticated) {
      settlements.current.clear();
      return;
    }
    if (settlements.current.size === 0) return;

    let active = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let polling = false;
    const bankVisibleTime = () => {
      const now = Date.now();
      for (const entry of settlements.current.values()) {
        if (entry.visibleSince !== null) {
          entry.visibleMs += now - entry.visibleSince;
          entry.visibleSince = null;
        }
      }
    };
    const schedule = () => {
      if (active && settlements.current.size > 0 && !tabHidden()) {
        timer = setTimeout(() => void poll(), SETTLEMENT_POLL_MS);
      }
    };
    const poll = async () => {
      if (!active || polling || tabHidden()) return;
      polling = true;
      let changed = false;
      for (const [runId, entry] of settlements.current) {
        if (!active) break;
        const activeMs = entry.visibleMs +
          (entry.visibleSince === null ? 0 : Date.now() - entry.visibleSince);
        if (activeMs > MAX_ACTIVE_POLL_MS) {
          settlements.current.delete(runId);
          changed = true;
          continue;
        }
        try {
          const run = await defaultAccountDataApi.getRun(entry.connectionId, runId);
          if (!active) break;
          if (!isRunActive(run)) {
            settlements.current.delete(runId);
            changed = true;
            void refreshUsage();
          }
        } catch {
          // A transient read failure cannot tell whether the hold settled.
          // Retry only while this run remains within the visible-time ceiling.
        }
      }
      polling = false;
      if (changed) setSettlementVersion((version) => version + 1);
      schedule();
    };
    const onVisibility = () => {
      if (!active) return;
      if (tabHidden()) {
        bankVisibleTime();
        if (timer) clearTimeout(timer);
        timer = null;
      } else {
        for (const entry of settlements.current.values()) {
          if (entry.visibleSince === null) entry.visibleSince = Date.now();
        }
        if (timer) clearTimeout(timer);
        timer = null;
        void poll();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    schedule();
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [isAuthenticated, refreshUsage, settlementVersion]);

  useEffect(() => {
    // Only probe usage for an authenticated user — this provider is mounted
    // app-wide (so the top bar's calendar write surfaces are covered on every
    // layout), and public/marketing pages have no token.
    if (!canProbe) {
      usageRequest.current++;
      return;
    }
    // The refresh updates state only after its awaited API request resolves.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refreshUsage();
  }, [canProbe, userPlan, refreshUsage]);

  // A billed turn anywhere (Studio, Assistant, the post modal) ends
  // with `notifyCreditsSpent()`: one listener here instead of every composer
  // reaching for this context.
  useEffect(() => {
    const onSpent = () => { void refreshUsage(); };
    window.addEventListener(CREDITS_SPENT_EVENT, onSpent);
    return () => window.removeEventListener(CREDITS_SPENT_EVENT, onSpent);
  }, [refreshUsage]);

  // Credits spent outside this tab — an AI app over MCP, another tab — fire no
  // event here. Re-read on return (the tab shown again, or the window focused
  // after another app), at most once per RETURN_REFRESH_MIN_MS and never right
  // after a read that already ran. The settlement poll above
  // keeps its own visibility handling.
  useEffect(() => {
    if (!canProbe) return;
    const onReturn = () => {
      if (tabHidden()) return;
      if (Date.now() - lastUsageReadAt.current < RETURN_REFRESH_MIN_MS) return;
      void refreshUsage();
    };
    document.addEventListener("visibilitychange", onReturn);
    window.addEventListener("focus", onReturn);
    return () => {
      document.removeEventListener("visibilitychange", onReturn);
      window.removeEventListener("focus", onReturn);
    };
  }, [canProbe, refreshUsage]);

  const { formatMessage } = useIntl();
  const blockDraft = useCallback((): boolean => {
    const gate = locked ? cloudLines.calendarGate?.(formatMessage) : undefined;
    if (!gate) return false;
    const detail: LimitErrorDetail = {
      code: "feature_locked",
      metric: FEATURE,
      plan,
      localized: true,
      title: gate.title,
      upgrade_message: gate.message,
      benefits: [
        formatMessage({ id: "calendar.gate.benefit_schedule", defaultMessage: "Schedule posts to all your channels" }),
        formatMessage({ id: "calendar.gate.benefit_auto", defaultMessage: "Auto-publish or get reminders at the best times" }),
        formatMessage({ id: "calendar.gate.benefit_views", defaultMessage: "Today, week and month views of every post" }),
      ],
    };
    notifyLimitError(detail);
    return true;
  }, [locked, plan, formatMessage]);
  const blockWrite = useCallback(() => planFirst() || blockDraft(), [planFirst, blockDraft]);

  const creditsKnown = probed || !canProbe;
  const value = useMemo<CalendarGateContextValue>(
    () => ({ locked, creditBalance, creditsKnown, refreshUsage, trackSettlement, blockWrite, blockDraft }),
    [locked, creditBalance, creditsKnown, refreshUsage, trackSettlement, blockWrite, blockDraft]
  );

  return (
    <CalendarGateContext.Provider value={value}>
      {children}
    </CalendarGateContext.Provider>
  );
}

export function useCalendarGate(): CalendarGateContextValue {
  const ctx = useContext(CalendarGateContext);
  if (!ctx) {
    throw new Error("useCalendarGate must be used within a CalendarGateProvider");
  }
  return ctx;
}

/**
 * The same context without the guard.
 *
 * For a provider that only wants `refreshUsage` after it spends credits and
 * must still mount in a unit test that does not carry the whole app shell —
 * the app itself always has this provider (`app/layout.tsx`). Null means "no
 * gate here", never "no credits".
 */
export function useOptionalCalendarGate(): CalendarGateContextValue | null {
  return useContext(CalendarGateContext);
}
