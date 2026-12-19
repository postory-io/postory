"use client";

import type { ComponentType, ReactNode } from "react";
import Link from "next/link";
import { ChevronRight } from "lucide-react";

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

/**
 * The connector card's body: one divided list, one row per thing you can do
 * with the account.
 *
 * Split out of `ConnectorCard.tsx` — the card owns which rows a
 * platform gets, this file owns what a row looks like. The seam is "which
 * affordances exist" vs "how one is drawn", which is why the platform branching
 * stays in the card and nothing platform-specific lives here.
 *
 * The whole row is the click target, so a row is exactly one element: a `Link`
 * when it navigates, a `button` when it opens a drawer, and a plain `div` when
 * the destination is not there yet (a row while setup is pending). That last
 * case is why the disabled state is NOT a disabled `<button>` — a disabled
 * button swallows the pointer events its own tooltip needs.
 */

type IconComponent = ComponentType<{ className?: string }>;

export interface ConnectorCardRowProps {
  icon: IconComponent;
  title: string;
  /** The line under the title. A node, because most of them are live digests. */
  description: ReactNode;
  /** Navigates. Mutually exclusive with `onClick`. */
  href?: string;
  onClick?: () => void;
  testId?: string;
  /** A status dot beside the title — `emerald`/`amber` class, nothing else. */
  dotClassName?: string;
  /**
   * The icon's colour. One hue per row, from the tokens that already name that
   * thing elsewhere — the Data accent, the clay brand, the schedule's own
   * green/amber. Sizing stays here; only colour is the caller's.
   */
  iconClassName?: string;
  /**
   * Renders the row flat and non-interactive with this tooltip: a row whose
   * destination is not there yet (setup pending); everything else navigates.
   */
  unavailableTooltip?: string;
}

const ROW_BASE =
  "flex w-full items-center gap-3 px-6 py-3 text-left transition-colors";

function RowBody({
  icon: Icon,
  title,
  description,
  dotClassName,
  iconClassName,
  muted,
  chevron,
}: {
  icon: IconComponent;
  title: string;
  description: ReactNode;
  dotClassName?: string;
  iconClassName?: string;
  muted: boolean;
  chevron: boolean;
}) {
  return (
    <>
      <Icon
        className={cn(
          "size-5 shrink-0",
          muted ? "text-muted-foreground/50" : iconClassName ?? "text-muted-foreground",
        )}
      />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5">
          <span
            className={cn(
              "text-sm font-medium",
              muted ? "text-muted-foreground" : "text-foreground",
            )}
          >
            {title}
          </span>
          {dotClassName && (
            <span
              aria-hidden
              data-testid="connector-row-dot"
              className={cn("size-1.5 shrink-0 rounded-full", dotClassName)}
            />
          )}
        </span>
        <span className="mt-0.5 block min-w-0">{description}</span>
      </span>
      {chevron && (
        <ChevronRight
          aria-hidden
          className="size-4 shrink-0 text-muted-foreground/40"
        />
      )}
    </>
  );
}

export function ConnectorCardRow({
  icon,
  title,
  description,
  href,
  onClick,
  testId,
  dotClassName,
  iconClassName,
  unavailableTooltip,
}: ConnectorCardRowProps) {
  if (unavailableTooltip) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          {/* `tabIndex` so the tooltip is reachable without a pointer — the row
              itself is inert, so nothing else here would take focus. */}
          <div
            tabIndex={0}
            data-testid={testId}
            className={cn(ROW_BASE, "cursor-default")}
          >
            <RowBody
              icon={icon}
              title={title}
              description={description}
              dotClassName={dotClassName}
              iconClassName={iconClassName}
              muted
              chevron={false}
            />
          </div>
        </TooltipTrigger>
        <TooltipContent>
          <p>{unavailableTooltip}</p>
        </TooltipContent>
      </Tooltip>
    );
  }

  const interactive = cn(
    ROW_BASE,
    "hover:bg-muted/50 focus-visible:outline-none focus-visible:bg-muted/50",
  );

  if (href) {
    return (
      <Link href={href} data-testid={testId} className={interactive}>
        <RowBody
          icon={icon}
          title={title}
          description={description}
          dotClassName={dotClassName}
          iconClassName={iconClassName}
          muted={false}
          chevron
        />
      </Link>
    );
  }

  return (
    <button type="button" onClick={onClick} data-testid={testId} className={interactive}>
      <RowBody
        icon={icon}
        title={title}
        description={description}
        dotClassName={dotClassName}
        iconClassName={iconClassName}
        muted={false}
        chevron
      />
    </button>
  );
}

/** The list itself: full-bleed inside `CardContent`, hairlines between rows. As
 *  the card's last element it draws no bottom rule: the card's own edge closes it
 *  (a rule there left an empty band on the LinkedIn card). */
export function ConnectorCardRowList({ children }: { children: ReactNode }) {
  return (
    <div className="-mx-6 divide-y divide-border border-y border-border last:border-b-0">
      {children}
    </div>
  );
}
