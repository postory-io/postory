"use client";

import { ArrowRight, Check } from "lucide-react";
import type { ReactNode } from "react";
import { useIntl } from "react-intl";

import { AppTile } from "@/components/landing/home/HomeMarks";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { useNetworks } from "@/contexts/NetworksContext";

import { BlockButton, type BlockHandlers } from "./BlockButton";
import { bandValues, type BoardForm, type BlockId, type Panel, type PanelRow } from "./board";
import { CellArt } from "./CellArt";
import { HideX, viewAttrs } from "./parts";
import { offeredNetworks } from "./offeredNetworks";
import type { SetupStepId } from "./setupSteps";

/** The checklist's progress: a small ring and "1 of 4 done" (done or skipped; the lead's eyebrow says the same). */
function Progress({ done, total }: { done: number; total: number }) {
  const intl = useIntl();
  const r = 8;
  const length = 2 * Math.PI * r;
  return (
    <span className="sb-progress">
      <svg viewBox="0 0 20 20" width={20} height={20} aria-hidden className="sb-ring">
        <circle cx={10} cy={10} r={r} className="sb-ring-track" />
        <circle
          cx={10}
          cy={10}
          r={r}
          className="sb-ring-fill"
          strokeDasharray={length}
          strokeDashoffset={length * (1 - (total ? done / total : 0))}
        />
      </svg>
      <span data-testid="start-setup-progress">
        {intl.formatMessage({ id: "start.band.setup.count", defaultMessage: "{done} of {total} done" }, { done, total })}
      </span>
    </span>
  );
}

/** A step's real marks: the networks this server offers side by side as equals, or the AI apps. */
function StepMarks({ id }: { id: string }) {
  const catalog = useNetworks();
  if ((id as SetupStepId) === "connect") {
    return (
      <span className="sb-marks" aria-hidden>
        {offeredNetworks(catalog).map((n) => (
          <PlatformBadge key={n.key} platform={n.key} size={18} iconSize={11} />
        ))}
      </span>
    );
  }
  if ((id as SetupStepId) === "ai") {
    return (
      <span className="sb-marks" aria-hidden>
        <AppTile app="chatgpt" scope="sb-chatgpt" />
        <AppTile app="claude" scope="sb-claude" />
      </span>
    );
  }
  return null;
}

/** The row's words: its title on one line (or `title`, the title as a button) with its marks, a dim one-line sub. */
function RowText({ row, title }: { row: PanelRow; title?: ReactNode }) {
  const intl = useIntl();
  return (
    <span className="sb-row-tx">
      <span className="sb-row-head">
        <span className="sb-row-title">{title ?? intl.formatMessage(row.title, bandValues(intl, row.title))}</span>
        <StepMarks id={row.id} />
      </span>
      <span className="sb-row-sub">{intl.formatMessage(row.sub, bandValues(intl, row.sub))}</span>
    </span>
  );
}

/**
 * A setup step: its number or tick, its words, then "Next", "Done", an arrow,
 * or an optional step's quiet Skip — skipped, the row is struck through and
 * dimmed with Undo in Skip's place. A step with a button is wholly that button
 * (its title's hit area stretches over the row, an arrow at its end); Skip and
 * Undo sit above that hit area. The next step's row is the lead's button again
 * for the mouse (its "Next" tag and words too), hidden from the keyboard and
 * screen readers, which have the lead's.
 */
function StepRow({ row, handlers }: { row: PanelRow; handlers: BlockHandlers }) {
  const intl = useIntl();
  const step = row.step!;
  const go = row.cta;
  const title = intl.formatMessage(row.title, bandValues(intl, row.title));
  const state = step.done ? "done" : step.skipped ? "skipped" : "open";
  // The next step's Skip is the lead's, beside its button.
  const skip = step.skippable && !step.next && handlers.onSkip && (
    <button
      type="button"
      className="sb-quiet sb-row-skip"
      data-testid={`start-setup-skip-${row.id}`}
      onClick={() => handlers.onSkip!(row.id as SetupStepId)}
    >
      {intl.formatMessage({ id: "start.band.setup.skip", defaultMessage: "Skip" })}
    </button>
  );
  return (
    <div
      className="sb-row"
      data-state={state}
      data-next={step.next ? "true" : undefined}
      data-go={go ? "true" : undefined}
      data-optional={step.optional ? "true" : undefined}
      data-blocked={step.blocked ? "true" : undefined}
    >
      <span className="sb-tick" aria-hidden>
        {step.done ? <Check size={12} strokeWidth={3} /> : step.n}
      </span>
      <RowText
        row={row}
        title={
          go ? (
            <BlockButton
              block={row.block}
              entry={row.id}
              form="list"
              cta={row.cta!}
              handlers={handlers}
              variant="stretch"
              mirror={step.next}
            >
              {title}
            </BlockButton>
          ) : undefined
        }
      />
      <span className="sb-row-end">
        {step.next && (
          <span className="sb-tag">{intl.formatMessage({ id: "start.band.setup.next", defaultMessage: "Next" })}</span>
        )}
        {skip}
        {step.skipped && handlers.onUndo ? (
          <button
            type="button"
            className="sb-quiet sb-row-skip"
            data-testid={`start-setup-undo-${row.id}`}
            onClick={() => handlers.onUndo!(row.id as SetupStepId)}
          >
            {intl.formatMessage({ id: "start.band.setup.undo", defaultMessage: "Undo" })}
          </button>
        ) : go && !skip && !step.next ? (
          <ArrowRight aria-hidden size={15} />
        ) : step.done ? (
          <span className="sb-row-note">{intl.formatMessage({ id: "start.band.setup.done", defaultMessage: "Done" })}</span>
        ) : null}
      </span>
    </div>
  );
}

/**
 * A message for the agent as a small card: what it makes on top, its outcome
 * under. One button (it seeds the composer, never sends); the words it sends
 * rise over the visual as the user's chat bubble on hover and focus, and
 * name the button with the title.
 */
function PromptCell({ row, handlers }: { row: PanelRow; handlers: BlockHandlers }) {
  const intl = useIntl();
  if (!row.cta) return null;
  return (
    <BlockButton block={row.block} entry={row.id} form="list" cta={row.cta} handlers={handlers} variant="cell">
      <span className="sb-cell-title">{intl.formatMessage(row.title, bandValues(intl, row.title))}</span>{" "}
      <span className="sb-cell-top">
        {row.art ? <CellArt art={row.art} /> : <span className="sb-art" aria-hidden />}
        <span className="sb-bubble">
          <span>{intl.formatMessage(row.sub, bandValues(intl, row.sub))}</span>
        </span>
      </span>
    </BlockButton>
  );
}

/**
 * The list panel. The setup checklist: rows with hairlines (its progress
 * ring, the next step tinted and marked, done ones dimmed, the networks' and
 * AI apps' real marks). "Ask the agent": a line under the title says what a
 * click does, then up to four cards in a 2×2 grid, each showing what its
 * message makes. Either one's Hide is the round X in its top-right corner.
 */
export function ListPanel({
  panel,
  handlers,
  onHide,
}: {
  panel: Panel;
  handlers: BlockHandlers;
  onHide: (dismissKey: string, block: BlockId, entry: string, form: BoardForm) => void;
}) {
  const intl = useIntl();
  const title =
    panel.kind === "checklist"
      ? intl.formatMessage({ id: "start.band.setup.title", defaultMessage: "Get Postory ready" })
      : intl.formatMessage({ id: "start.band.prompts.title", defaultMessage: "Ask the agent" });
  // Its Hide's analytics, as the old band's rows sent them.
  const [block, entry]: [BlockId, string] = panel.kind === "checklist" ? ["setup", "setup"] : ["try-this", "prompts"];
  const next = panel.rows.find((r) => r.step?.next)?.id;
  // The round X in the top-right corner, as the lead and the tiles have it.
  const hide = panel.dismissKey ? (
    <span className="sb-panel-x">
      <HideX testId="start-panel-hide" onHide={() => onHide(panel.dismissKey!, block, entry, "list")} />
    </span>
  ) : null;
  const items = (render: (row: PanelRow) => ReactNode) =>
    panel.rows.map((row, position) => (
      <li
        key={row.id}
        data-testid="start-panel-row"
        data-id={row.id}
        {...(row.view ? viewAttrs(row.block, row.id, position, "list") : {})}
      >
        {render(row)}
      </li>
    ));

  return (
    <section
      className="sb-panel"
      data-testid="start-panel"
      data-kind={panel.kind}
      data-state={next}
      data-x={hide ? "" : undefined}
      aria-labelledby="start-panel-title"
    >
      {hide}
      {panel.kind === "checklist" ? (
        <>
          <header className="sb-panel-head">
            <h2 id="start-panel-title" className="sb-panel-title">
              {title}
            </h2>
            <Progress done={panel.done} total={panel.total} />
          </header>
          <ul className="sb-rows">{items((row) => <StepRow row={row} handlers={handlers} />)}</ul>
        </>
      ) : (
        <>
          <header className="sb-panel-head">
            <div className="sb-panel-heading">
              <h2 id="start-panel-title" className="sb-panel-title">
                {title}
              </h2>
              <p className="sb-panel-hint">
                {intl.formatMessage({
                  id: "start.band.prompts.hint",
                  defaultMessage: "Pick one. It goes into the chat box above.",
                })}
              </p>
            </div>
          </header>
          <ul className="sb-cells" data-count={panel.rows.length}>
            {items((row) => <PromptCell row={row} handlers={handlers} />)}
          </ul>
        </>
      )}
    </section>
  );
}
