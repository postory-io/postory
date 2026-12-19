/** The look at app density for the writing screens (Studio,
 * calendar, drafts, the post editor): rounded, 1px --line2 borders, --panel
 * surfaces, small sentence-case labels, the display face for titles and big
 * figures, status as a small dot in --run / --wait / --block. Built on the
 * shared recipes in components/ui/visual-recipes.ts. */

import { cn } from "@/lib/utils";

/** A page title inside the app: the display face, tight. */
export const APP_TITLE_CLASS = "font-display font-title tracking-[-0.045em] leading-[0.95] text-ink";

/** A mono micro label that reads as data (a count, a time, a platform). */
export const MONO_META_CLASS = "text-[11px] tabular-nums";

/** A ruled panel: the surface a block of the app sits on. */
export const RULED_PANEL_CLASS = "rounded-xl border border-line2 bg-panel";

/** Hover on a selectable tile or row: a clay rule and a faint clay wash, never a lift. */
export const CLAY_HOVER_CLASS = "transition-colors hover:border-spot-text hover:bg-spot-text/[0.05]";

export type StatusTone = "run" | "wait" | "block" | "idle";

const DOT_TONE: Record<StatusTone, string> = {
  run: "bg-run",
  wait: "bg-wait",
  block: "bg-block",
  idle: "bg-[var(--idle)]",
};

/** A status dot: published / sent (run), queued or pending (wait), failed (block), draft (idle). `pulse`: it is going out now, or its next part is on its way. */
export function StatusDot({ tone, pulse = false, className }: { tone: StatusTone; pulse?: boolean; className?: string }) {
  const dot = <i aria-hidden className={cn("inline-block size-1.5 shrink-0 rounded-full", DOT_TONE[tone], !pulse && className)} />;
  if (!pulse) return dot;
  return (
    <span aria-hidden data-testid="status-dot-pulse" className={cn("relative inline-grid size-1.5 shrink-0 place-items-center", className)}>
      <i className={cn("absolute inset-0 animate-ping rounded-full opacity-60 [animation-duration:1.6s] motion-reduce:hidden", DOT_TONE[tone])} />
      {dot}
    </span>
  );
}
