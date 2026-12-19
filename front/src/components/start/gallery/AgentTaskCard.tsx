"use client";

import { ArrowRight } from "lucide-react";
import { useIntl, type IntlShape, type MessageDescriptor } from "react-intl";

import { cn } from "@/lib/utils";

import { slotDate, WEEK_DAYS, type WeekSlot } from "./week";
import type { AgentTask } from "./agentTasks";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { PLATFORM_LABEL } from "./galleryData";

const when = (intl: IntlShape, d: Date) =>
  intl.formatDate(d, { weekday: "short", hour: "numeric", minute: "2-digit" });

function Receipt({ tone, children }: { tone: "run" | "idle"; children: string }) {
  return (
    <p className="mt-3 flex items-center gap-2 text-[12.5px] font-medium text-dim">
      <span aria-hidden className={cn("size-2 shrink-0 rounded-full", tone === "run" ? "bg-run" : "bg-idle")} />
      <span className="truncate">{children}</span>
    </p>
  );
}

/** Next week's slots: the posts already there, and the five the agent placed. */
const TAKEN: WeekSlot[] = [
  { day: 1, row: 0 },
  { day: 3, row: 2 },
  { day: 4, row: 2 },
];
const PLANNED: WeekSlot[] = [
  { day: 0, row: 2 },
  { day: 1, row: 1 },
  { day: 2, row: 2 },
  { day: 3, row: 0 },
  { day: 5, row: 1 },
];
const has = (list: WeekSlot[], day: number, row: number) => list.some((s) => s.day === day && s.row === row);

/**
 * The result visuals below are exported on their own (the start page's "Ask
 * the agent" cells draw them scaled down): each fills the width it is given.
 */

/** Next week's grid: the posts already there in grey, the five the agent placed in lime. */
export function PlanWeek() {
  const intl = useIntl();
  return (
    <div aria-hidden className="grid grid-cols-7 gap-1">
      {WEEK_DAYS.map((d, day) => (
        <div key={day} className="flex flex-col gap-1">
          <span className="text-center text-[11px] font-medium text-faint">
            {intl.formatDate(d, { weekday: "narrow" })}
          </span>
          {[0, 1, 2].map((row) => (
            <span
              key={row}
              className={cn(
                "h-5 rounded-[6px]",
                has(PLANNED, day, row)
                  ? "bg-gradient-to-br from-spot to-[color-mix(in_srgb,var(--spot)_55%,#3ec7a8)] shadow-[0_2px_8px_-3px_var(--spot)]"
                  : has(TAKEN, day, row)
                    ? "bg-line2"
                    : "bg-panel",
              )}
            />
          ))}
        </div>
      ))}
    </div>
  );
}

function PlanResult() {
  const intl = useIntl();
  return (
    <>
      <PlanWeek />
      <Receipt tone="run">
        {intl.formatMessage(
          {
            id: "start.gallery.plan_receipt",
            defaultMessage: "{count, plural, one {# post scheduled} other {# posts scheduled}}",
          },
          { count: PLANNED.length },
        )}
      </Receipt>
    </>
  );
}

function SlotRow({ platform, date, struck, lit }: { platform: AgentTask["platform"]; date: Date; struck?: boolean; lit?: boolean }) {
  const intl = useIntl();
  return (
    <span
      className={cn(
        "flex items-center gap-2 rounded-[12px] px-2.5 py-1.5 text-[12.5px] tabular-nums",
        lit ? "bg-run/12 text-ink ring-1 ring-run/30" : "bg-panel text-dim",
      )}
    >
      <PlatformBadge platform={platform} size={16} />
      <span className={cn(struck && "line-through decoration-faint")}>{when(intl, date)}</span>
    </span>
  );
}

const MOVED_TO = slotDate({ day: 4, row: 2 });

/** The post's old time struck, an arrow, its new time lit. */
export function MoveChips({ platform }: { platform: AgentTask["platform"] }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <SlotRow platform={platform} date={slotDate({ day: 3, row: 0 })} struck />
      <ArrowRight aria-hidden className="size-4 text-faint" />
      <SlotRow platform={platform} date={MOVED_TO} lit />
    </div>
  );
}

function MoveResult({ task }: { task: AgentTask }) {
  const intl = useIntl();
  const to = MOVED_TO;
  return (
    <>
      <MoveChips platform={task.platform} />
      <Receipt tone="run">
        {`${intl.formatMessage({ id: "studio.receipt.moved", defaultMessage: "Moved" })} · ${when(intl, to)} · ${PLATFORM_LABEL[task.platform]}`}
      </Receipt>
    </>
  );
}

/** a6's one post, the same text on X, Threads and Bluesky (no rewrite per network by default). */
export const VERSIONS: { platform: AgentTask["platform"]; text: MessageDescriptor; line: number }[] = [
  {
    platform: "x",
    text: { id: "start.gallery.a6.x", defaultMessage: "We now open at 7 AM on weekdays ☕ Same beans, earlier start." },
    line: 48,
  },
  {
    platform: "threads",
    text: {
      id: "start.gallery.a6.threads",
      defaultMessage: "We now open at 7 AM on weekdays ☕ Same beans, earlier start.",
    },
    line: 48,
  },
  {
    platform: "bluesky",
    text: { id: "start.gallery.a6.bluesky", defaultMessage: "We now open at 7 AM on weekdays ☕ Same beans, earlier start." },
    line: 48,
  },
];

/**
 * One post on three networks: each network's mark beside its text (`text`),
 * or beside one line of its length — the small "Ask the agent" cell's drawing.
 */
export function VersionsFigure({ text = false }: { text?: boolean }) {
  const intl = useIntl();
  return (
    <ul className="flex flex-col gap-1.5">
      {VERSIONS.map((v) => (
        <li key={v.platform} className={cn("flex gap-2 rounded-[12px] bg-panel px-2.5", text ? "items-start py-2" : "items-center py-1.5")}>
          <PlatformBadge platform={v.platform} size={16} className={text ? "mt-px" : undefined} />
          {text ? (
            <span className="text-[12.5px] leading-snug text-ink">{intl.formatMessage(v.text)}</span>
          ) : (
            <span aria-hidden className="flex-1">
              <span className="block h-[6px] rounded-full bg-ink/25" style={{ width: `${v.line}%` }} />
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function VersionsResult() {
  const intl = useIntl();
  return (
    <>
      <VersionsFigure text />
      <Receipt tone="run">
        {intl.formatMessage(
          {
            id: "start.gallery.a6.receipt",
            defaultMessage: "The same post on {count, plural, one {# network} other {# networks}}",
          },
          { count: VERSIONS.length },
        )}
      </Receipt>
    </>
  );
}

/** One thing the agent did for someone: their message, then what happened. */
export function AgentTaskCard({ task }: { task: AgentTask }) {
  const intl = useIntl();
  return (
    <div className="p-4">
      <div className="ml-auto w-fit max-w-[92%] rounded-[16px] rounded-br-[6px] bg-gradient-to-br from-panel to-[color-mix(in_srgb,var(--panel)_70%,var(--spot))] px-3.5 py-2 text-[13.5px] leading-snug text-ink">
        {intl.formatMessage(task.prompt)}
      </div>
      <div className="mt-3 rounded-[16px] border border-line2/70 bg-background/60 p-3">
        {task.result === "plan" && <PlanResult />}
        {task.result === "move" && <MoveResult task={task} />}
        {task.result === "versions" && <VersionsResult />}
      </div>
      <p className="mt-3 flex items-center gap-1.5 text-[12px] text-dim">
        {/* The Postory Agent's mark: the black P on the lime tile, as on the landing hero. */}
        <span aria-hidden className="inline-flex size-4 shrink-0 items-center justify-center rounded-[5px] bg-spot">
          <span
            className="size-2.5 bg-spot-ink"
            style={{ WebkitMask: "url(/postory.svg) center/contain no-repeat", mask: "url(/postory.svg) center/contain no-repeat" }}
          />
        </span>
        {intl.formatMessage({ id: "start.gallery.agent_label", defaultMessage: "Agent task" })}
        <span className="ml-auto flex items-center gap-1">
          {(task.platforms ?? [task.platform]).map((p) => (
            <PlatformBadge key={p} platform={p} size={16} />
          ))}
        </span>
      </p>
    </div>
  );
}
