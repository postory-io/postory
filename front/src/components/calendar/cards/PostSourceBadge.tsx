"use client";
import { useIntl } from "react-intl";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { isAgentWrite } from "@/lib/provenance";
import { cn } from "@/lib/utils";
import type { CalendarPostItem } from "@/types/calendar";
import { resolvePostSource } from "./postSource";

/** The `created_via` values that get a badge; `web` (and anything else) none. */
export function hasSourceBadge(createdVia?: string | null): boolean {
  return isAgentWrite(createdVia) || createdVia === "repeat" || createdVia === "rss";
}

/**
 * Where a post came from, when not the web: an AI app (its logo and name), an
 * API key, a repeating series' copy, or a draft from an RSS feed. Small, in a
 * meta row; the tooltip says it in full with the via-chip's own copy ("via API
 * key · n8n"). The calendar card draws the same source as its top strip
 * (`CardSourceStrip`), Postory's own agent included.
 */
export function PostSourceBadge({
  item,
  iconOnly = false,
  className,
}: {
  /** Who wrote it — a calendar item, or any row carrying the same three fields. */
  item: Pick<CalendarPostItem, "createdVia" | "clientKind" | "clientLabel">;
  iconOnly?: boolean;
  className?: string;
}) {
  const intl = useIntl();
  const source = hasSourceBadge(item.createdVia) ? resolvePostSource(item, intl, { withAgent: false }) : null;
  if (!source) return null;

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          data-testid="post-source-badge"
          data-source={item.createdVia ?? undefined}
          aria-label={source.full}
          className={cn("inline-flex min-w-0 shrink items-center gap-1 text-foreground-tertiary", className)}
        >
          {source.icon}
          {!iconOnly && <span className="truncate">{source.short}</span>}
        </span>
      </TooltipTrigger>
      <TooltipContent side="top">{source.full}</TooltipContent>
    </Tooltip>
  );
}
