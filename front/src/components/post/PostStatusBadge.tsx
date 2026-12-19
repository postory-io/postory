"use client";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";
import { resolvePostStatus } from "@/lib/postStatusStyle";
import type {
  ScheduledPostMode,
  ScheduledPostStatus,
} from "@/types/scheduled-post";

type Variant = "pill" | "text";
type Size = "xs" | "sm";

interface Props {
  status: ScheduledPostStatus;
  /** Reminder post past its scheduled time — upgrades pending → "overdue". */
  overdue?: boolean;
  /** Publish mode — a pending "reminder" post reads "Reminder", not "Scheduled". */
  mode?: ScheduledPostMode;
  /** A failed delivery's code: media_unavailable reads "Needs new media". */
  failureCode?: string | null;
  /** A TikTok upload delivered to the user's TikTok inbox: reads "Sent to your TikTok inbox". */
  tiktokInbox?: boolean;
  /** `pill` = tinted background; `text` = icon + colored label, no background. */
  variant?: Variant;
  size?: Size;
  className?: string;
}

const SIZE: Record<Size, { text: string; icon: string; gap: string; pad: string }> = {
  // Matches the (now smaller) task card's inline "Overdue" pill.
  xs: { text: "text-[9px]", icon: "size-2", gap: "gap-1", pad: "px-1 py-0.5" },
  sm: { text: "text-[10px]", icon: "size-3", gap: "gap-1.5", pad: "px-1.5 py-0.5" },
};

/**
 * The single status badge used everywhere a scheduled post's status is shown
 * (calendar cards, schedule views, calendar pills, post-editor chips). Pulls
 * label + dot + colors from the shared `resolvePostStatus` source of truth.
 */
export function PostStatusBadge({
  status,
  overdue,
  mode,
  failureCode,
  tiktokInbox,
  variant = "pill",
  size = "xs",
  className,
}: Props) {
  const intl = useIntl();
  const st = resolvePostStatus(status, overdue, mode, failureCode);
  const sz = SIZE[size];
  const rawLabel = tiktokInbox
    ? intl.formatMessage({ id: "tiktok.review.done_inbox", defaultMessage: "Sent to your TikTok inbox" })
    : intl.formatMessage({ id: st.labelKey, defaultMessage: st.defaultLabel });
  // The chassis sets status labels in mono caps; the text keeps the locale's own case.
  const label = rawLabel.charAt(0).toUpperCase() + rawLabel.slice(1);
  // A status reads by its dot (--run / --wait / --block / --idle), not a tinted pill.
  // Publishing turns, as the composer's channel avatars do; every other status is its dot.
  const icon = st.key === "posting"
    ? <Loader2 aria-hidden className={cn("size-2.5 shrink-0 animate-spin motion-reduce:animate-none", st.iconClass)} />
    : <i aria-hidden className={cn("inline-block size-1.5 shrink-0 rounded-full", st.dotClass)} />;

  if (variant === "text") {
    return (
      <span
        className={cn(
          "inline-flex items-center leading-none",
          sz.gap,
          sz.text,
          st.textClass,
          className
        )}
      >
        {icon}
        {label}
      </span>
    );
  }

  return (
    <span
      className={cn(
        "inline-flex items-center rounded-xl border border-line2 leading-tight",
        sz.gap,
        sz.pad,
        sz.text,
        st.badgeClass,
        className
      )}
    >
      {icon}
      {/* Its own truncating box: a caller that lets the pill shrink (min-w-0,
          e.g. a narrow Week card) gets "SCHEDU…" inside the pill's border
          instead of the pill running past its container's edge. */}
      <span className="truncate">{label}</span>
    </span>
  );
}
