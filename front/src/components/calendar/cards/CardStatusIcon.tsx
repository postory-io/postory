"use client";
import { needsNewMedia } from "@/lib/postStatusStyle";
import { cn } from "@/lib/utils";
import { Hint } from "@/components/ui/tooltip";
import { NEEDS_MEDIA_ICON, STATUS_ICON, type CardStatusKind } from "./cardStatus";

/**
 * A card's status as one small icon in a soft disc of its colour
 * (`STATUS_ICON`): its word and why on hover or focus (`title`, from
 * `cardStatusTitle`), the same as its label. A post waiting to go out breathes
 * a soft halo; one going out now turns. Both hold still on reduced motion.
 */
export function CardStatusIcon({
  kind,
  title,
  failureCode,
  size = 18,
  focusable = true,
  className,
}: {
  kind: CardStatusKind;
  /** The status in full: the hint and the label. */
  title: string;
  /** A failed delivery's code: a deleted gallery file shows its own icon. */
  failureCode?: string | null;
  /** The disc's diameter, px. */
  size?: number;
  /** A tab stop, so the hint opens from the keyboard too. */
  focusable?: boolean;
  className?: string;
}) {
  const { icon, color } = STATUS_ICON[kind];
  const Icon = needsNewMedia(kind, failureCode) ? NEEDS_MEDIA_ICON : icon;
  return (
    <Hint content={title} tapToOpen={false}>
      <span
        data-testid="card-status-icon"
        data-status={kind}
        role="img"
        aria-label={title}
        tabIndex={focusable ? 0 : undefined}
        onKeyDown={(e) => {
          // Enter and Space belong to the icon's hint, never the card's open or pick-up.
          if (e.key === "Enter" || e.key === " ") e.stopPropagation();
        }}
        className={cn(
          "relative inline-grid shrink-0 place-items-center rounded-full outline-none focus-visible:ring-1 focus-visible:ring-current",
          className,
        )}
        style={{ width: size, height: size, color, backgroundColor: `color-mix(in srgb, ${color} 16%, transparent)` }}
      >
        {kind === "scheduled" && (
          <span
            aria-hidden
            className="pointer-events-none absolute inset-[3px] animate-ping rounded-full opacity-40 [animation-duration:2.4s] motion-reduce:hidden"
            style={{ backgroundColor: color }}
          />
        )}
        <Icon
          aria-hidden
          strokeWidth={2.25}
          className={cn("relative", kind === "publishing" && "animate-spin motion-reduce:animate-none")}
          style={{ width: Math.round(size * 0.62), height: Math.round(size * 0.62) }}
        />
      </span>
    </Hint>
  );
}
