"use client";

import type { ComponentProps, ReactNode } from "react";

import { CardMediaThumb } from "@/components/calendar/cards/CardMedia";
import { CardStatusIcon } from "@/components/calendar/cards/CardStatusIcon";
import type { CardStatusKind } from "@/components/calendar/cards/cardStatus";
import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import type { CalendarMedia } from "@/types/calendar";

interface PostRowProps extends Omit<ComponentProps<"div">, "children" | "onClick" | "onKeyDown"> {
  /** The accounts it goes to (`CardAvatars`). */
  lead: ReactNode;
  /** The lead's slot: one width down the list, so the rows line up. */
  leadClassName?: string;
  /** Who wrote it (`CardSourceMark`). */
  source?: ReactNode;
  /** Its time; null keeps an empty slot, undefined none at all. */
  time?: ReactNode;
  /** The time in full, on hover. */
  fullTime?: string | null;
  /** The time stays on a phone (the Plan, a list of times); "fit": only as wide as it is, to leave the copy its room. */
  phoneTime?: boolean | "fit";
  text: string;
  media?: CalendarMedia[];
  /** Marks before and after the thumbnail. */
  marks?: ReactNode;
  badge?: ReactNode;
  status: { kind: CardStatusKind; title: string; failureCode?: string | null };
  /** The row's own menu. */
  end?: ReactNode;
  onOpen: () => void;
}

/**
 * One post on one line: the Calendar list's compact row (`PostListRow`) and the
 * Studio Plan's — the accounts, the source, the time, one line of copy, the first
 * media and the status icon. A click (or Enter) opens it.
 */
export function PostRow({
  lead, leadClassName = "w-[4.75rem]", source, time, fullTime = null, phoneTime = false, text, media = [], marks, badge, status, end, onOpen, className, ...rest
}: PostRowProps) {
  return (
    <div
      role="button"
      tabIndex={0}
      data-status={status.kind}
      {...rest}
      onClick={onOpen}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget || (e.key !== "Enter" && e.key !== " ")) return;
        e.preventDefault();
        onOpen();
      }}
      className={cn(
        "flex min-h-11 w-full min-w-0 cursor-pointer items-center gap-2.5 bg-background px-3 py-1.5 text-left transition-colors hover:bg-muted/40",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        className,
      )}
    >
      {/* A fixed slot (three accounts and "+N"), so every row's source, time and text line up. The accounts'
          avatars with their network badges, as in the sidebars (was bare network logos). */}
      <span className={cn("flex shrink-0 items-center", leadClassName)}>{lead}</span>
      {source}
      {time !== undefined && (
        <Hint content={fullTime} tapToOpen={false}>
          <span className={cn("w-[4.25rem] shrink-0 font-mono text-[11px] font-medium tabular-nums text-dim", !phoneTime && "max-sm:hidden", phoneTime === "fit" && "max-sm:w-auto")}>
            {time}
          </span>
        </Hint>
      )}
      <span className={cn("min-w-0 flex-1 truncate text-[13px] leading-snug", status.kind === "published" ? "text-foreground-tertiary" : "text-foreground")}>
        {text}
      </span>
      {marks}
      {media.length > 0 && <CardMediaThumb media={media} className="size-7 max-sm:hidden" />}
      {badge}
      <CardStatusIcon kind={status.kind} failureCode={status.failureCode} title={status.title} />
      {end}
    </div>
  );
}
