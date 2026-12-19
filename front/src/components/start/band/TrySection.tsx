"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, ChevronLeft, ChevronRight } from "lucide-react";
import { useIntl } from "react-intl";

import { TryAutomation, type ConnectionProps } from "./TryAutomation";
import { bandValues, partRange, type BoardForm, type BlockId } from "./board";
import { viewAttrs } from "./parts";
import { TryArt } from "./TryArt";
import { examplesFor, TRY_CHAPTERS, type TryChapterId, type TryProgress, type TryStep } from "./trySteps";
import { scrolledBy } from "@/lib/direction";

type Topic = TryChapterId | "all" | "automation";

/** Native snapping handles touch and trackpads. Measure the actual row, including a partial last page. */
function useExamplesRow(topic: Topic, count: number) {
  const ref = useRef<HTMLUListElement>(null);
  const [edges, setEdges] = useState({ first: true, last: true });
  useEffect(() => {
    const row = ref.current;
    if (!row) return;
    const measure = () => {
      const first = scrolledBy(row) <= 1;
      const last = scrolledBy(row) + row.clientWidth >= row.scrollWidth - 1;
      setEdges((prev) => prev.first === first && prev.last === last ? prev : { first, last });
    };
    measure();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(row);
    row.addEventListener("scroll", measure, { passive: true });
    return () => {
      observer?.disconnect();
      row.removeEventListener("scroll", measure);
    };
  }, [topic, count]);
  const move = (direction: number) => {
    const row = ref.current;
    if (!row || row.children.length < 2) return;
    const stride = row.children[1].getBoundingClientRect().left - row.children[0].getBoundingClientRect().left;
    row.scrollBy({ left: stride * direction });
  };
  return { ref, move, ...edges };
}

export function TrySection({
  progress,
  setup,
  media,
  handlers,
  onTry,
  onHide,
}: ConnectionProps & {
  progress: TryProgress;
  onTry?: (step: TryStep, prompt: string, select: [number, number] | null) => void;
  onHide: (dismissKey: string, block: BlockId, entry: string, form: BoardForm) => void;
}) {
  const intl = useIntl();
  const [picked, setPicked] = useState<Topic>("all");
  const chapters = TRY_CHAPTERS.filter((c) => progress.open.some((step) => step.chapter === c.id));
  const topic = picked === "automation" || chapters.some((c) => c.id === picked) ? picked : "all";
  const automate = topic === "automation";
  const steps = automate ? [] : examplesFor(progress.open, topic);
  const { ref, move, first, last } = useExamplesRow(topic, steps.length);
  if (!onTry || !progress.open.length) return null;
  const filters = [
    { id: "all" as const, title: { id: "start.band.try.all", defaultMessage: "All examples" } },
    { id: "automation" as const, title: { id: "start.band.try.auto.tab", defaultMessage: "Automation" } },
    ...chapters,
  ];
  const compact = {
    all: { id: "start.band.try.short.all", defaultMessage: "All" },
    write: { id: "start.band.try.short.write", defaultMessage: "Posts" },
    edit: { id: "start.band.try.short.edit", defaultMessage: "Edits" },
  };
  const start = (step: TryStep) => {
    handlers.onClick("try-this", step.id, "prompt", "row");
    const prompt = intl.formatMessage(step.prompt, bandValues(intl, step.prompt));
    onTry(step, prompt, step.select ? partRange(prompt, intl.formatMessage(step.select)) : null);
  };
  return (
    <section className="sb-try" aria-labelledby="start-try-title" data-testid="start-try" data-open={progress.open.length}>
      <header className="sb-try-head">
        <h2 id="start-try-title">{intl.formatMessage({ id: "start.band.try.section", defaultMessage: "Try what Postory can do" })}</h2>
        {!automate && <span className="sb-progress" data-testid="start-try-progress" role="status">
          {intl.formatMessage({ id: "start.band.try.count", defaultMessage: "{done} of {total} tried" }, { done: progress.done, total: progress.total })}
        </span>}
        {automate && setup?.ai_connected && (
          <Link className="sb-manage" href="/settings/ai-apps" onClick={() => handlers.onClick("try-this", "auto-manage", "link", "row")}>
            {intl.formatMessage({ id: "start.band.try.auto.manage", defaultMessage: "Manage agents" })}<ArrowUpRight size={14} />
          </Link>
        )}
        <p>{automate ? intl.formatMessage({ id: "start.band.try.auto.line", defaultMessage: "Choose an app to create posts or a channel to publish them." }) : intl.formatMessage({
          id: "start.band.try.section_line",
          defaultMessage: "Pick an example, then edit it in chat before you send.",
        })}</p>
      </header>
      <div className="sb-try-tabs" role="group"
        aria-label={intl.formatMessage({ id: "start.gallery.filter_label", defaultMessage: "Kinds of examples" })}
        data-testid="start-try-chapters">
        {filters.map(({ id, title }) => (
          <button key={id} type="button" aria-pressed={topic === id} data-testid="start-try-chapter" data-id={id}
            onClick={(event) => {
              handlers.onClick("try-this", `chapter-${id}`, "link", "row");
              setPicked(id);
              event.currentTarget.scrollIntoView?.({ block: "nearest", inline: "nearest" });
            }}>
            {id === "visuals" || id === "video" || id === "automation" ? intl.formatMessage(title) : (
              <>
                <span className="sb-long">{intl.formatMessage(title)}</span>
                <span className="sb-short">{intl.formatMessage(compact[id])}</span>
              </>
            )}
          </button>
        ))}
      </div>
      {!automate && !(first && last) && (
        <div className="sb-try-arrows">
          <button type="button" aria-disabled={first} onClick={() => !first && move(-1)}
            aria-label={intl.formatMessage({ id: "start.band.try.previous", defaultMessage: "Previous example" })}>
            <ChevronLeft size={18} />
          </button>
          <button type="button" aria-disabled={last} onClick={() => !last && move(1)}
            aria-label={intl.formatMessage({ id: "start.band.try.next", defaultMessage: "Next example" })}>
            <ChevronRight size={18} />
          </button>
        </div>
      )}
      {automate ? <TryAutomation media={media} setup={setup} handlers={handlers} /> : (
        <ul key={topic} ref={ref} className="sb-try-list" aria-labelledby="start-try-title">
          {steps.map((step, position) => {
            const title = intl.formatMessage(step.title);
            return (
              <li key={step.id}>
                <article className="sb-tc" data-testid="start-try-card" data-id={step.id} data-art={step.art.kind === "doc" ? step.art.variant : step.art.kind}
                  {...viewAttrs("try-this", step.id, position, "row")}>
                  <div className="sb-tc-art">
                    <TryArt art={step.art} label={title} />
                  </div>
                  <div className="sb-tc-tx">
                    <h3 id={`try-${step.id}`}>{title}</h3>
                    <p>{intl.formatMessage(step.line)}</p>
                    <div className="sb-tc-actions">
                      <button className="sb-stretch" type="button" data-testid="start-try-go" onClick={() => start(step)}
                        aria-labelledby={`try-go-${step.id} try-${step.id}`} id={`try-go-${step.id}`}>
                        {intl.formatMessage({ id: "start.band.try.use", defaultMessage: "Try in chat" })}
                        <ArrowUpRight size={16} aria-hidden />
                      </button>
                      <button className="sb-quiet" type="button" data-testid="start-try-hide"
                        aria-label={intl.formatMessage({ id: "start.band.try.skip", defaultMessage: "Skip {title}" }, { title })}
                        onClick={() => onHide(step.dismissKey, "try-this", step.id, "row")}>
                        {intl.formatMessage({ id: "start.band.setup.skip", defaultMessage: "Skip" })}
                      </button>
                    </div>
                  </div>
                </article>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
