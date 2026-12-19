"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { useIntl } from "react-intl";

import { bandValues, linkRange, partRange, type BlockAction, type BlockCta, type BlockId, type BoardForm } from "./board";
import type { SetupStepId } from "./setupSteps";

/** A prompt a band button puts in the composer, and where it came from. */
export interface BandSeed {
  block: BlockId;
  entry: string;
  prompt: string;
  /** The part of the prompt to select for the user's own (a link, a topic), or null: the caret at the end. */
  select: [number, number] | null;
}

/** An in-place action under way, or done (the resend: "Sending…", then "Sent"). */
export type ActionState = "sending" | "sent";

/** What the board's buttons call back to: the composer, the in-place actions, analytics. */
export interface BlockHandlers {
  /** A prompt to the composer; absent, prompt buttons go. */
  onTry?: (seed: BandSeed) => void;
  onAction: (action: BlockAction) => void;
  /** Each in-place action's state, while it has one. */
  actionState?: Partial<Record<BlockAction, ActionState>>;
  /** Every press, for `start_band_clicked`. */
  onClick: (block: BlockId, entry: string, cta: BlockCta["kind"] | "hide" | "skip" | "undo", form: BoardForm) => void;
  /** An optional setup step's Skip, and its Undo. */
  onSkip?: (step: SetupStepId) => void;
  onUndo?: (step: SetupStepId) => void;
}

/**
 * The look of a board button: `link` the lime text link (a strip, a checklist
 * row), `pill` the lead's one lime pill, `stretch` a small tile's title whose
 * hit area is the whole tile, `cell` a whole "Ask the agent" card (its
 * content the children).
 */
type Variant = "link" | "pill" | "stretch" | "cell";
const CLASS: Record<Variant, string> = { link: "sb-go", pill: "sb-pill", stretch: "sb-stretch", cell: "sb-cell" };

/**
 * One board button, whatever it does: a seeded prompt ("Try it"; it never
 * sends), a link or an in-place action. `children` replace the label and its
 * arrow (a tile's title, a row's content).
 */
export function BlockButton({
  block,
  entry,
  form,
  cta,
  handlers,
  variant = "link",
  mirror = false,
  children,
}: {
  block: BlockId;
  entry: string;
  form: BoardForm;
  cta: BlockCta;
  handlers: BlockHandlers;
  variant?: Variant;
  /** Another button's twin for the pointer (the next step's row, the lead's button again): out of the tab order and the accessibility tree. */
  mirror?: boolean;
  children?: ReactNode;
}) {
  const intl = useIntl();
  const className = CLASS[variant];
  const clicked = () => handlers.onClick(block, entry, cta.kind, form);
  const twin = mirror ? ({ tabIndex: -1, "aria-hidden": true } as const) : {};
  const body = (label: string) =>
    children ?? (
      <>
        {label}
        <ArrowRight aria-hidden size={16} />
      </>
    );
  switch (cta.kind) {
    case "link":
      return (
        <Link href={cta.href} className={className} data-testid="start-board-cta" onClick={clicked} {...twin}>
          {body(intl.formatMessage(cta.label))}
        </Link>
      );
    case "action": {
      const state = handlers.actionState?.[cta.action];
      const label =
        state === "sending"
          ? intl.formatMessage({ id: "start.band.verify.sending", defaultMessage: "Sending…" })
          : state === "sent"
            ? intl.formatMessage({ id: "start.band.verify.sent", defaultMessage: "Sent. Check your inbox." })
            : intl.formatMessage(cta.label);
      return (
        <button
          type="button"
          className={className}
          data-testid="start-board-cta"
          disabled={state !== undefined}
          {...twin}
          onClick={() => {
            clicked();
            handlers.onAction(cta.action);
          }}
        >
          {body(label)}
        </button>
      );
    }
    case "prompt": {
      const { onTry } = handlers;
      // No composer to seed: no button, but a tile's or row's own words stay.
      if (!onTry) return children ? <>{children}</> : null;
      return (
        <button
          type="button"
          className={className}
          data-testid="start-board-cta"
          {...twin}
          onClick={() => {
            clicked();
            const prompt = intl.formatMessage(cta.prompt, bandValues(intl, cta.prompt));
            const select =
              cta.select === undefined
                ? null
                : cta.select === "link"
                  ? linkRange(prompt)
                  : partRange(prompt, intl.formatMessage(cta.select));
            onTry({ block, entry, prompt, select });
          }}
        >
          {body(intl.formatMessage(cta.label ?? { id: "start.band.try", defaultMessage: "Try it" }))}
        </button>
      );
    }
  }
}
