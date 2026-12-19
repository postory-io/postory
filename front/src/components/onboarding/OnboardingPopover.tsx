"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight } from "lucide-react";
import { useIntl } from "react-intl";

import { ConnectAccountsModal } from "@/components/connectors/ConnectAccountsModal";
import { bandValues, SETUP_KEY } from "@/components/start/band/board";
import { hiddenFlag, hiddenKeys } from "@/components/start/band/flags";
import {
  SETUP_DONE_FLAG,
  STEP_TEXT,
  stepCta,
  stepResolved,
  VOICE_BLOCKED_LINE,
  VOICE_READY_LINE,
  type SetupStep,
} from "@/components/start/band/setupSteps";
import { SERVICE_NAME } from "@/components/start/band/setupPaths";
import { TRY_STEPS, triedSteps, tryChapters, tryProgress, type TryStep } from "@/components/start/band/trySteps";
import { useSetupProgress } from "@/components/start/band/useSetupProgress";
import { useRecordSetupDone } from "@/components/start/band/useSetupSkips";
import { useAccessState } from "@/hooks/useAccessState";
import { useAuth } from "@/hooks/useAuth";
import { useNetworks } from "@/contexts/NetworksContext";
import { setOnboardingFlag } from "@/services/onboarding";

import { NextStepCard, StepTick } from "./OnboardingItemRow";
import { OnboardingProgressRing } from "./OnboardingProgressRing";
import { StepMarks } from "./setupPosters";
import { useJourneyVisibility } from "./useJourneyVisibility";
import "./setup.css";

/**
 * The header "Setup" launcher — on every page, Home too (
 * over PROJECT decision 6.1's step-aside on Home). It counts and
 * lists exactly what Home's checklist does (`setupSteps` over
 * `GET /api/home/setup`): the pill shows the steps left, the panel the same
 * steps in the same words, numbered, the next one as its card with its poster
 * and one button; an optional step (the AI app, the writing style) has a quiet
 * Skip, and skipped is struck through with Undo. Gone for good once setup is
 * finished (`start_setup_done`, or every step done or skipped).
 *
 * Under setup, "Try Postory" ("…"): every
 * step of the walk under the composer (`trySteps`) under its chapter, numbered, struck through once tried or skipped; any
 * one, tried too, opens Home with its ask in the composer (`/app?try=<id>`) — a tried step leaves Home's rows, so here
 * is where it is tried again. The launcher stays while either has a step open, its
 * ring counting setup first, then the tries.
 *
 * View mode sees the same panel; a step, an example or a Skip opens the plans over the page.
 */

/**
 * An unverified user has no Setup launcher: the panel's requests need a
 * verified email — they got a 401. Nothing below mounts, so
 * nothing fetches; the pill appears once the refreshed user is verified.
 */
export function OnboardingPopover() {
  const { user } = useAuth();
  if (user?.is_email_verified !== true) return null;
  return <SetupLauncher />;
}

function SetupLauncher() {
  const router = useRouter();
  const { user, refreshUser } = useAuth();
  const intl = useIntl();
  // The connect step's line names the networks this server offers: drawn again when their catalog arrives.
  useNetworks();
  const [isOpen, setIsOpen] = useState(false);
  const [connectModalOpen, setConnectModalOpen] = useState(false);
  const visibility = useJourneyVisibility();
  const popoverRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  // Hidden ("Hide setup") is a dismissal, not a completion: the launcher stays
  // as a quiet "Setup · 1/3" with "Show setup" to undo it.
  const setupDone = user?.onboarding_checklist?.[SETUP_DONE_FLAG] === true;
  const { isReadOnly, planFirst } = useAccessState();
  const checklist = user?.onboarding_checklist;
  const tryFacts = useMemo(() => ({ tried: triedSteps(checklist), hidden: hiddenKeys(checklist) }), [checklist]);
  const dismissed = checklist?.skipped_all === true || tryFacts.hidden.has(SETUP_KEY);
  // Read the setup facts while setup or a try step is open (a fact can only close a step, so a null read decides it).
  const anyTryOpen = tryProgress({ ...tryFacts, setup: null }, TRY_STEPS).open.length > 0;
  const { setup, steps, progress, reload, skip, undo } = useSetupProgress(!setupDone || anyTryOpen);
  const tries = tryProgress({ ...tryFacts, setup }, TRY_STEPS);
  useRecordSetupDone({ enabled: !setupDone && !isReadOnly, finished: progress?.finished === true });

  useEffect(() => {
    if (!isOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target as Node)) setIsOpen(false);
    };
    // Esc hands focus back to the pill (it would otherwise fall to <body>);
    // an outside click leaves focus wherever the user clicked.
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setIsOpen(false);
      triggerRef.current?.focus();
    };
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", onKey);
    };
  }, [isOpen]);

  // Never opens on its own: it stays the quiet way in.
  if (!progress) return null;
  const setupOpen = !setupDone && !progress.finished;
  const tryOpen = tries.open.length > 0;
  if (!setupOpen && !tryOpen) return null;
  const ring = setupOpen ? progress : tries;

  /** In view mode: the plans in place of the act. The panel closes; the pill keeps the focus they give back. */
  const plansInstead = () => {
    if (!isReadOnly) return false;
    triggerRef.current?.focus();
    setIsOpen(false);
    return planFirst();
  };

  const tryStep = (step: TryStep) => {
    if (plansInstead()) return;
    setIsOpen(false);
    router.push(`/app?try=${step.id}`);
  };
  const skipTry = (step: TryStep) => {
    if (plansInstead()) return;
    setOnboardingFlag(hiddenFlag(step.dismissKey))
      .then(() => refreshUser())
      .catch((error: unknown) => console.error("Failed to skip a Try Postory step:", error));
  };

  const voiceId = setup?.voice_connection_id ?? null;

  const open = (step: SetupStep) => {
    const cta = stepCta(step, voiceId);
    if (!cta || plansInstead()) return;
    setIsOpen(false);
    if (cta.kind === "action") setConnectModalOpen(true);
    else if (cta.kind === "link") router.push(cta.href);
    // A prompt seeds Home's composer: the start page is where a post is written.
    else router.push("/app");
  };

  const handleToggle = () => {
    const opening = !isOpen;
    setIsOpen(opening);
    if (opening) reload();
  };

  // Skip: the last open step skipped finishes setup — the panel goes, a toast offers Undo.
  const skipStep = (step: SetupStep) => {
    if (plansInstead()) return;
    skip(step.id, { finishes: steps.every((s) => s.id === step.id || stepResolved(s)) });
  };
  const skipButton = (step: SetupStep) => (
    <button type="button" className="sp-quiet" onClick={() => skipStep(step)} data-testid={`onboarding-skip-${step.id}`}>
      {intl.formatMessage({ id: "start.band.setup.skip", defaultMessage: "Skip" })}
    </button>
  );

  return (
    <>
      {/* ml-2: the bell-to-Setup gap reads as wide as the balance-to-bell one. */}
      <div className="relative ml-2" ref={popoverRef}>
        <OnboardingProgressRing
          completed={ring.done}
          total={ring.total}
          compact={dismissed}
          expanded={isOpen}
          onClick={handleToggle}
          triggerRef={triggerRef}
        />

        {isOpen && (
          <div
            data-testid="onboarding-popover"
            // Inside the header, not portaled: keeps the bar's control sizing out.
            data-topbar-panel
            // Desktop hangs it off the pill's right edge. Below sm the panel
            // pins to the viewport under the top bar (--app-topbar-h), 12px gutters.
            // Its height is capped at every width — the page card it opens in
            // clips what runs past its bottom — so a short screen scrolls the steps.
            className="sp absolute right-0 top-full z-50 mt-2 flex max-h-[calc(100dvh-var(--app-topbar-h,64px)-2rem)] w-[min(400px,calc(100vw-24px))] flex-col overflow-hidden max-sm:fixed max-sm:inset-x-3 max-sm:top-[calc(var(--app-topbar-h,3.25rem)+6px)] max-sm:mt-0 max-sm:max-h-[calc(100dvh-var(--app-topbar-h,3.25rem)-1.5rem)] max-sm:w-auto"
          >
            {setupOpen && (
            <div className="sp-head">
              <div className="sp-head-tx">
                <p className="sp-h">
                  {intl.formatMessage({ id: "start.band.setup.title", defaultMessage: "Get Postory ready" })}
                </p>
                <p className="sp-sub" data-testid="onboarding-progress-text">
                  {intl.formatMessage(
                    { id: "start.band.setup.count", defaultMessage: "{done} of {total} done" },
                    { done: progress.done, total: progress.total },
                  )}
                </p>
              </div>
              <ProgressDial done={progress.done} total={progress.total} />
            </div>
            )}

            {!setupOpen && (
              <div className="sp-head">
                <div className="sp-head-tx">
                  <p className="sp-h">{intl.formatMessage({ id: "start.band.try.section", defaultMessage: "Try what Postory can do" })}</p>
                  <p className="sp-sub">
                    {intl.formatMessage({ id: "start.band.try.count", defaultMessage: "{done} of {total} tried" }, { done: tries.done, total: tries.total })}
                  </p>
                </div>
                <ProgressDial done={tries.done} total={tries.total} />
              </div>
            )}

            <div className="sp-list max-sm:flex-1">
              {setupOpen && <>
              {steps.map((step, index) => {
                const number = index + 1;
                const title = step.client && !step.done
                  ? intl.formatMessage({ id: "start.setup.set_up", defaultMessage: "Set up {name}" }, { name: SERVICE_NAME[step.client] })
                  : intl.formatMessage(STEP_TEXT[step.id].title);
                if (step.id === progress.next) {
                  const line = step.client === "api" || step.client === "n8n"
                    ? step.keyPending ? { id: "start.setup.test_line", defaultMessage: "Send your first request to check that your key works." }
                      : { id: "start.setup.api", defaultMessage: "Create an API key, then send a test request from your app." }
                    : step.client === "make" || step.client === "zapier"
                      ? { id: "start.setup.workflow_line", defaultMessage: "Send a draft to Postory from your workflow." }
                      : STEP_TEXT[step.id].line;
                  const cta = stepCta(step, voiceId);
                  return (
                    <NextStepCard
                      key={step.id}
                      step={step}
                      number={number}
                      title={title}
                      line={intl.formatMessage(line, bandValues(intl, line))}
                      actions={
                        <>
                          {cta && (
                            <button type="button" className="sp-pill" onClick={() => open(step)} data-testid={`onboarding-go-${step.id}`}>
                              {intl.formatMessage(cta.label ?? { id: "start.band.try", defaultMessage: "Try it" })}
                              <ArrowRight aria-hidden className="size-3.5" />
                            </button>
                          )}
                          {step.optional && skipButton(step)}
                        </>
                      }
                    />
                  );
                }
                const state = step.done ? "done" : step.skipped ? "skipped" : "open";
                const sub = step.id === "voice" && step.done ? VOICE_READY_LINE : step.blocked ? VOICE_BLOCKED_LINE : STEP_TEXT[step.id].short;
                const actionable = !step.skipped && stepCta(step, voiceId) !== null && (!step.done || step.id === "voice");
                return (
                  <div
                    key={step.id}
                    data-testid={`onboarding-item-${step.id}`}
                    className="sp-row"
                    data-state={state}
                    data-blocked={step.blocked ? "true" : undefined}
                  >
                    <button type="button" className="sp-row-main" onClick={() => open(step)} disabled={!actionable}>
                      <StepTick state={state} number={number} optional={step.optional} />
                      <span className="sp-row-tx">
                        <span className="sp-row-label">{title}</span>
                        {state === "open" && <span className="sp-row-line">{intl.formatMessage(sub)}</span>}
                      </span>
                      <StepMarks stepKey={step.id} />
                      {step.done && (
                        <span className="sp-row-state">
                          {intl.formatMessage({ id: "start.band.setup.done", defaultMessage: "Done" })}
                        </span>
                      )}
                    </button>
                    {step.skipped ? (
                      <button type="button" className="sp-quiet" onClick={() => undo(step.id)} data-testid={`onboarding-undo-${step.id}`}>
                        {intl.formatMessage({ id: "start.band.setup.undo", defaultMessage: "Undo" })}
                      </button>
                    ) : (
                      step.optional && !step.done && skipButton(step)
                    )}
                  </div>
                );
              })}
              </>}

              {tryOpen && (
                <div className="sp-try" data-testid="onboarding-try">
                  {setupOpen && (
                    <p className="sp-sec">
                      <span>{intl.formatMessage({ id: "start.band.try.section", defaultMessage: "Try what Postory can do" })}</span>
                      <span className="sp-sec-n">
                        {intl.formatMessage({ id: "start.band.try.count", defaultMessage: "{done} of {total} tried" }, { done: tries.done, total: tries.total })}
                      </span>
                    </p>
                  )}
                  {tryChapters(tries).map(({ chapter, rows, done, total }, index) => (
                    <div key={chapter.id} className="sp-try-ch" data-testid={`onboarding-try-chapter-${chapter.id}`}>
                    <p className="sp-ch">
                      <span>
                        {index + 1}. {intl.formatMessage(chapter.title)}
                      </span>
                      {total > 0 && <span className="sp-sec-n">{done}/{total}</span>}
                    </p>
                  {rows.map(({ step, state, n }) => (
                    <div key={step.id} className="sp-row" data-state={state} data-testid={`onboarding-try-${step.id}`}>
                      <button type="button" className="sp-row-main" onClick={() => tryStep(step)}>
                        <StepTick state={state} number={n} />
                        <span className="sp-row-tx">
                          <span className="sp-row-label">{intl.formatMessage(step.title)}</span>
                          {state === "open" && <span className="sp-row-line">{intl.formatMessage(step.line)}</span>}
                        </span>
                      </button>
                      {state === "open" && (
                        <button type="button" className="sp-quiet" onClick={() => skipTry(step)} data-testid={`onboarding-try-skip-${step.id}`}>
                          {intl.formatMessage({ id: "start.band.setup.skip", defaultMessage: "Skip" })}
                        </button>
                      )}
                    </div>
                  ))}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {setupOpen && (
            <div className="sp-foot">
              {dismissed ? (
                <button
                  type="button"
                  className="sp-pill"
                  data-testid="onboarding-show-setup"
                  disabled={visibility.busy}
                  onClick={() => void visibility.show().then((shown) => shown && setIsOpen(false))}
                >
                  {intl.formatMessage({ id: "onboarding.popover.show_setup", defaultMessage: "Show setup" })}
                </button>
              ) : (
                <button
                  type="button"
                  data-testid="onboarding-hide-setup"
                  disabled={visibility.busy}
                  onClick={() => {
                    setIsOpen(false);
                    void visibility.hide();
                  }}
                  className="sp-quiet"
                >
                  {intl.formatMessage({ id: "onboarding.popover.hide_setup", defaultMessage: "Hide setup" })}
                </button>
              )}
            </div>
            )}
          </div>
        )}
      </div>

      <ConnectAccountsModal
        open={connectModalOpen}
        onOpenChange={setConnectModalOpen}
        title={intl.formatMessage({ id: "start.band.setup.connect.label", defaultMessage: "Connect a channel" })}
        entryPoint="onboarding"
        onConnected={() => {
          void refreshUser();
          reload();
        }}
      />
    </>
  );
}

/** Setup's progress as a ring, "1/4" inside it. */
function ProgressDial({ done, total }: { done: number; total: number }) {
  const intl = useIntl();
  const r = 19;
  const length = 2 * Math.PI * r;
  const share = total > 0 ? Math.min(1, done / total) : 0;
  return (
    <div
      className="sp-dial"
      role="img"
      aria-label={intl.formatMessage(
        { id: "onboarding.popover.setup_label", defaultMessage: "Setup: {completed} of {total} steps done" },
        { completed: done, total },
      )}
    >
      <svg viewBox="0 0 46 46" aria-hidden>
        <circle className="sp-dial-track" cx="23" cy="23" r={r} />
        {share > 0 && <circle className="sp-dial-fill" cx="23" cy="23" r={r} strokeDasharray={length} strokeDashoffset={length * (1 - share)} />}
      </svg>
      <span className="sp-dial-n" data-testid="onboarding-progress" aria-hidden>
        {done}/{total}
      </span>
    </div>
  );
}
