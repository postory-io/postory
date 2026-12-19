"use client";

import type { ReactNode } from "react";
import { Check } from "lucide-react";
import { useIntl } from "react-intl";

import type { SetupStep } from "@/components/start/band/setupSteps";

import { StepMarks, useStepPoster } from "./setupPosters";

type StepState = "done" | "skipped" | "open";

/** A step's round tick: its number while open or skipped (an optional step's ring dashed), a lime check once done. */
export function StepTick({
  state,
  number,
  next = false,
  optional = false,
}: {
  state: StepState;
  number: number;
  next?: boolean;
  optional?: boolean;
}) {
  return (
    <span
      className="sp-tick"
      data-state={state}
      data-next={next ? "true" : undefined}
      data-optional={optional ? "true" : undefined}
      aria-hidden
    >
      {state === "done" ? <Check className="size-3" strokeWidth={3} /> : number}
    </span>
  );
}

/**
 * The next step's card: its poster (the band's picture of the same step),
 * the tick and "Next", its marks, its words, and `actions` — its one button
 * (and an optional step's Skip).
 */
export function NextStepCard({
  step,
  number,
  title,
  line,
  actions,
}: {
  step: SetupStep;
  number: number;
  title: ReactNode;
  line: ReactNode;
  actions?: ReactNode;
}) {
  const intl = useIntl();
  const base = useStepPoster(step.loop);
  const poster = step.client === "n8n" ? "/videos/home/n8n-workflow.webp"
    : step.client && step.client !== step.loop ? undefined : base;
  return (
    <div className="sp-next" data-testid={`onboarding-item-${step.id}`} data-state="open" data-next="true">
      {poster && (
        <div className="sp-poster">
          {/* eslint-disable-next-line @next/next/no-img-element -- a versioned static poster, shown only while the panel is open */}
          <img src={poster} alt="" loading="lazy" decoding="async" />
        </div>
      )}
      <div className="sp-next-tx">
        <div className="sp-meta">
          <StepTick state="open" number={number} next optional={step.optional} />
          <span className="sp-tag">{intl.formatMessage({ id: "start.band.setup.next", defaultMessage: "Next" })}</span>
          {!step.client && <StepMarks stepKey={step.id} />}
        </div>
        <h3 className="sp-title">{title}</h3>
        <p className="sp-line">{line}</p>
        {actions && <div className="sp-acts">{actions}</div>}
      </div>
    </div>
  );
}
