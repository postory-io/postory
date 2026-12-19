"use client";
import { FileText } from "lucide-react";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";

type Size = "xs" | "sm";

interface Props {
  size?: Size;
  className?: string;
}

const SIZE: Record<Size, { text: string; icon: string; gap: string; pad: string }> = {
  xs: { text: "text-[9px]", icon: "size-2", gap: "gap-0.5", pad: "px-1 py-0.5" },
  sm: { text: "text-[10px]", icon: "size-3", gap: "gap-1", pad: "px-1.5 py-0.5" },
};

/**
 * Neutral badge for unscheduled drafts shown on the calendar (its All and
 * Drafts filters). Drafts read quieter than colored scheduled/reminder badges.
 */
export function CalendarDraftBadge({ size = "xs", className }: Props) {
  const intl = useIntl();
  const sz = SIZE[size];
  const label = intl.formatMessage({ id: "post_status.draft", defaultMessage: "Draft" });

  return (
    <span
      className={cn(
        "inline-flex items-center rounded-xl border border-dashed border-line2 leading-tight",
        "bg-transparent text-faint",
        sz.gap,
        sz.pad,
        sz.text,
        className
      )}
    >
      <FileText className={cn(sz.icon, "shrink-0")} />
      {label}
    </span>
  );
}
