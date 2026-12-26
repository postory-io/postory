"use client";

import { Coins } from "lucide-react";
import { useContext, useEffect, useState } from "react";
import { useIntl } from "react-intl";

import { NextStepLabel } from "@/components/billing/plans/NextStepLabel";
import { useNextStep } from "@/components/billing/plans/useNextStep";
import { useBuyCredits } from "@/components/billing/BillingLimitProvider";
import { useCreditPurchaseReturn } from "@/components/billing/useCreditPurchaseReturn";
import { BTN_INK, BTN_SM } from "@/components/cards/cardStyles";
import { GLASS_POPOVER } from "@/components/chat/composer/glass";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useAccessState } from "@/hooks/useAccessState";
import { subscriptionModelLabel } from "@/hooks/useModelMenu";
import { cn } from "@/lib/utils";

import { stashStartDraft } from "./startDraft";

/** The checkout page brings a purchase opened on Home back to Home. */
const START_RETURN_PATH = "/app";

/** The most the hero waits for the credit state before it shows anyway (a slow or hung read). */
const REVEAL_CAP_MS = 1500;

/**
 * No credits to start a chat with: the notice shows and the composer holds its
 * send (never while the balance is unknown, nor read-only — that has its own say,
 * nor on an explicitly selected local subscription model `modelSlug`).
 */
export function useStartOutOfCredits(modelSlug?: string | null): boolean {
  const gate = useOptionalCalendarGate();
  const { isReadOnly } = useAccessState();
  const refs = useContext(ReferenceDataContext)?.data;
  const balance = gate?.creditBalance;
  if (subscriptionModelLabel(modelSlug, refs)) return false;
  return !isReadOnly && typeof balance === "number" && balance <= 0;
}

export interface StartNoticeState {
  /** The credit state is known: the hero may show without moving. */
  ready: boolean;
  outOfCredits: boolean;
}

/**
 * What the notices above the composer need, and whether it is known yet. They
 * stand above the composer, so the page holds the hero (and what is under it)
 * until it is, rather than pushing the composer down when it lands (
 * a 0-credit user's hero moved 54 then 68 px at ~0.9 s); after
 * REVEAL_CAP_MS the hero shows anyway.
 */
export function useStartNotices(modelSlug?: string | null): StartNoticeState {
  const gate = useOptionalCalendarGate();
  const outOfCredits = useStartOutOfCredits(modelSlug);
  // Home is where a purchase opened here returns (`START_RETURN_PATH`): this
  // page's one return handshake confirms it and says so.
  useCreditPurchaseReturn();
  const [late, setLate] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setLate(true), REVEAL_CAP_MS);
    return () => window.clearTimeout(timer);
  }, []);

  const known = gate?.creditsKnown ?? true;
  return { ready: known || late, outOfCredits };
}

/**
 * What stops a send before it starts, said above the composer. Out of credits:
 * the way to buy. Read-only is
 * not repeated here — the shell's billing banner states it with its action,
 * and the composer explains itself in place. The concurrency cap is the
 * send's own inline answer (it needs a request to know).
 */
export function StartNotices({
  state,
  draft = "",
  className,
}: {
  state: StartNoticeState;
  /** The composer's unsent message: kept across Checkout (startDraft). */
  draft?: string;
  className?: string;
}) {
  const intl = useIntl();
  const { openBuyCredits } = useBuyCredits();
  const step = useNextStep({ enabled: state.outOfCredits });
  if (!state.outOfCredits) return null;

  return (
    <div data-testid="start-out-of-credits" className={cn("flex flex-col gap-2", className)}>
      <div role="status" className={cn(GLASS_POPOVER, "flex flex-wrap items-center gap-3 rounded-2xl px-3 py-2")}>
        <Coins aria-hidden className="size-4 shrink-0 text-spot-text" />
        <span className="min-w-0 flex-1 text-[13px] text-foreground">
          {intl.formatMessage({
            id: "start.notices.out_of_credits",
            defaultMessage: "You’re out of credits.",
          })}{" "}
          {step.text}
        </span>
        {/* In place, as the composer's credit wall does: the typed message stays in the
            composer, and comes back after Checkout (startDraft). */}
        {step.freeTrial && (
          <button
            type="button"
            data-testid="start-notice-trial"
            onClick={() => {
              stashStartDraft(draft);
              step.freeTrial?.act();
            }}
            className={cn(BTN_INK, BTN_SM, "tap-target")}
          >
            {step.freeTrial.label}
          </button>
        )}
        <button
          type="button"
          onClick={() => {
            stashStartDraft(draft);
            openBuyCredits({ returnPath: START_RETURN_PATH });
          }}
          className={cn(BTN_INK, BTN_SM, "tap-target")}
        >
          <NextStepLabel />
        </button>
      </div>
    </div>
  );
}
