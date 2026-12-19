"use client";

import type { Ref } from "react";
import { Rocket, Settings2 } from "lucide-react";
import { useIntl } from "react-intl";

import { cn } from "@/lib/utils";

/** The pill's words hide below sm. */
const ICON_ONLY_CLASS = "max-sm:hidden";

interface OnboardingProgressRingProps {
  completed: number;
  total: number;
  /**
   * The journey is hidden from Home. The launcher stays — quieter, reading
   * "Setup · 1/4" rather than nagging — so hiding is never a one-way door.
   */
  compact?: boolean;
  /** Whether the popover it opens is open. */
  expanded?: boolean;
  onClick: () => void;
  /** The pill's button — the popover returns focus here on Escape. */
  triggerRef?: Ref<HTMLButtonElement>;
}

/**
 * Below sm the pill is its icon and count only: a phone bar has no room for the word beside the
 * page's title and the bar's other items (uk "…"). The aria-label names it at
 * every width.
 */
export function OnboardingProgressRing({
  completed,
  total,
  compact = false,
  expanded = false,
  onClick,
  triggerRef,
}: OnboardingProgressRingProps) {
  const intl = useIntl();
  const remaining = total - completed;
  // One name in both states — the journey is "Setup" whether it is on Home or
  // hidden; only the weight of the pill changes.
  const label = intl.formatMessage({ id: "onboarding.popover.setup", defaultMessage: "Setup" });
  const ariaLabel = intl.formatMessage(
    { id: "onboarding.popover.setup_label", defaultMessage: "Setup: {completed} of {total} steps done" },
    { completed, total },
  );

  if (compact) {
    return (
      <button
        ref={triggerRef}
        type="button"
        onClick={onClick}
        data-testid="onboarding-setup-trigger"
        data-variant="hidden"
        data-topbar-control
        aria-expanded={expanded}
        className="flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-xl border border-line2 px-3 py-1.5 text-xs text-dim transition-colors hover:border-spot-text hover:text-spot-text max-sm:gap-1 max-sm:px-2"
        aria-label={ariaLabel}
      >
        <Settings2 className="size-3.5" strokeWidth={1.5} aria-hidden />
        <span className={ICON_ONLY_CLASS}>{label}</span>
        {total > 0 && (
          // Below sm the header is crowded (uk "…" is long); the
          // count stays in the aria-label and the open panel.
          <span className="hidden tabular-nums sm:inline">
            · {completed}/{total}
          </span>
        )}
      </button>
    );
  }

  return (
    <button
      ref={triggerRef}
      type="button"
      onClick={onClick}
      data-testid="onboarding-setup-trigger"
      data-variant="active"
      data-topbar-control
      aria-expanded={expanded}
      className="flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-xl border border-line2 bg-panel px-3 py-1.5 text-xs text-ink transition-colors hover:border-spot-text hover:text-spot-text max-sm:gap-1 max-sm:px-2"
      aria-label={ariaLabel}
    >
      {/* A phone shows the count alone: the bar left the page's title ~60px ("Cale…"). */}
      <Rocket className={cn("size-3.5 text-spot-text", remaining > 0 && "max-sm:hidden")} strokeWidth={1.5} aria-hidden />
      <span className={ICON_ONLY_CLASS}>{label}</span>
      {remaining > 0 && (
        <span aria-hidden className="flex size-5 items-center justify-center bg-spot font-mono text-[11px] text-accent-foreground">
          {remaining}
        </span>
      )}
    </button>
  );
}
