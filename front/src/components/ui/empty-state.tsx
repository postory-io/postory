import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import type { ComponentType } from "react";
import type { IconBaseProps } from "react-icons/lib";

import { cn } from "@/lib/utils";

/**
 * The app's empty (and card-level error) state: a dashed card, an icon tile,
 * a heading, one line of description and at most one action. It is the card
 * `PostsEmptyState` introduced, lifted out so a page with nothing to list —
 * notifications, skills, billing — reads the same as Drafts does.
 *
 * `size="compact"` is for a state inside a page section (a failed list), where
 * the full-height card would push the rest of the page off screen.
 */
export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  size = "default",
  className,
  "data-testid": testId,
}: {
  icon: LucideIcon | ComponentType<IconBaseProps>;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  size?: "default" | "compact";
  className?: string;
  "data-testid"?: string;
}) {
  const compact = size === "compact";
  return (
    <div
      data-testid={testId}
      className={cn("w-full rounded-2xl border border-line2 bg-card shadow-card", className)}
    >
      <div
        className={cn(
          "flex w-full flex-col items-center justify-center px-6 text-center",
          compact ? "py-10" : "min-h-[20rem] py-14 sm:py-16",
        )}
      >
        <div
          aria-hidden
          className={cn(
            "flex items-center justify-center rounded-xl border border-line2 bg-panel",
            compact ? "size-12" : "size-16",
          )}
        >
          <Icon className={cn("text-dim", compact ? "size-6" : "size-8")} strokeWidth={1.5} />
        </div>
        <h2
          className={cn(
            "font-display font-title tracking-[-0.015em]",
            compact ? "mt-4 text-base" : "mt-6 text-xl sm:text-2xl",
          )}
        >
          {title}
        </h2>
        {description && (
          <p className="mt-2 max-w-md text-sm leading-relaxed text-muted-foreground">{description}</p>
        )}
        {action && <div className={compact ? "mt-5" : "mt-7"}>{action}</div>}
      </div>
    </div>
  );
}
