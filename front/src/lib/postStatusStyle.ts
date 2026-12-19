import {
  AlertCircle,
  AlertTriangle,
  Ban,
  Bell,
  BellRing,
  CalendarClock,
  CheckCircle2,
  Loader2,
  SkipForward,
  type LucideIcon,
} from "lucide-react";
import type {
  ScheduledPostMode,
  ScheduledPostStatus,
} from "@/types/scheduled-post";

// Chassis colours: a status reads by its dot and icon in --run (posted), --wait
// (scheduled, reminder, posting), --block (error, overdue) or --idle (cancelled,
// skipped, reminded); labels stay neutral mono, cards a plain rule.

/**
 * Display status for a scheduled post — the user-facing concept, distinct from
 * the raw `ScheduledPostStatus` enum. `pending` reads as "scheduled"; a reminder
 * post past its time reads as "overdue"; `failed` reads as "error".
 */
export type PostDisplayStatus =
  | "scheduled"
  | "reminder"
  | "reminded"
  | "posting"
  | "posted"
  | "cancelled"
  | "error"
  | "overdue"
  | "skipped"
  | "superseded";

export interface PostStatusStyle {
  key: PostDisplayStatus;
  /** i18n message id. */
  labelKey: string;
  /** English fallback (lowercase, matches the product's scheduling vocabulary). */
  defaultLabel: string;
  /** Status glyph. */
  Icon: LucideIcon;
  /** Icon color — independent of the badge text so e.g. a gray "posted" pill
   *  can carry a green check and a gray "error" pill a red triangle. */
  iconClass: string;
  /** Pill background + text (used by the `pill` badge variant). */
  badgeClass: string;
  /** Pill ring color — a soft tint of the badge color, mirroring the task
   *  card's "Overdue" pill so every status label reads the same way. */
  ringClass: string;
  /** Very light card background tint in the status color (active states get a
   *  faint color wash; terminal states a faint neutral). Replaces `bg-card`. */
  tintClass: string;
  /** Text-only label color (used by the `text` badge variant in dense calendars). */
  textClass: string;
  /** Full-card border color. Active states get a soft tint; terminal gray
   *  states fall back to the neutral border so columns of cards stay calm. */
  borderClass: string;
  /** The status dot (--run / --wait / --block, --idle for terminal-neutral). */
  dotClass: string;
  /** Animate the icon (in-progress "posting" only). */
  spin?: boolean;
}

const SCHEDULED: PostStatusStyle = {
  key: "scheduled",
  labelKey: "post_status.scheduled",
  defaultLabel: "scheduled",
  Icon: CalendarClock,
  iconClass: "text-wait-text",
  badgeClass: "bg-transparent text-dim",
  ringClass: "ring-line2",
  tintClass: "bg-panel",
  textClass: "text-dim",
  borderClass: "border-line2",
  dotClass: "bg-wait",
};

// A reminder-mode (manual-publish) post that's still pending and not yet due.
// Reads "Reminder" with a bell — the same vocabulary as the "Just remind me"
// schedule toggle — so it never looks like an auto-publishing "Scheduled" post.
const REMINDER: PostStatusStyle = {
  key: "reminder",
  labelKey: "post_status.reminder",
  defaultLabel: "reminder",
  Icon: Bell,
  iconClass: "text-wait-text",
  badgeClass: "bg-transparent text-dim",
  ringClass: "ring-line2",
  tintClass: "bg-panel",
  textClass: "text-dim",
  borderClass: "border-line2",
  dotClass: "bg-wait",
};

// A reminder whose time passed and whose nudge was sent (DB status 'reminded').
// Deliberately CALMER than the bright upcoming "Reminder": the nudge already
// fired, so the pill + card go neutral/muted (like the terminal states) while a
// violet bell keeps it recognizable as a reminder still awaiting manual publish.
const REMINDED: PostStatusStyle = {
  key: "reminded",
  labelKey: "post_status.reminded",
  defaultLabel: "reminded",
  Icon: BellRing,
  iconClass: "text-faint",
  badgeClass: "bg-transparent text-faint",
  ringClass: "ring-line2",
  tintClass: "bg-panel",
  textClass: "text-faint",
  borderClass: "border-line2",
  dotClass: "bg-[var(--idle)]",
};

const POSTING: PostStatusStyle = {
  key: "posting",
  labelKey: "post_status.posting",
  defaultLabel: "publishing",
  Icon: Loader2,
  iconClass: "text-wait-text",
  badgeClass: "bg-transparent text-dim",
  ringClass: "ring-line2",
  tintClass: "bg-panel",
  textClass: "text-dim",
  borderClass: "border-wait/50",
  dotClass: "bg-wait animate-pulse",
  spin: true,
};

const POSTED: PostStatusStyle = {
  key: "posted",
  labelKey: "post_status.posted",
  defaultLabel: "published",
  Icon: CheckCircle2,
  // Gray label, green check — "done successfully".
  iconClass: "text-run-text",
  badgeClass: "bg-transparent text-faint",
  ringClass: "ring-line2",
  tintClass: "bg-panel",
  textClass: "text-faint",
  borderClass: "border-line2",
  dotClass: "bg-run",
};

const CANCELLED: PostStatusStyle = {
  key: "cancelled",
  labelKey: "post_status.cancelled",
  defaultLabel: "cancelled",
  Icon: Ban,
  iconClass: "text-faint",
  badgeClass: "bg-transparent text-faint",
  ringClass: "ring-line2",
  tintClass: "bg-panel",
  textClass: "text-faint",
  borderClass: "border-line2",
  dotClass: "bg-[var(--idle)]",
};

const ERROR: PostStatusStyle = {
  key: "error",
  labelKey: "post_status.error",
  defaultLabel: "failed",
  Icon: AlertTriangle,
  // Gray label/border, red icon — failures stay neutral-weight but catch the eye.
  iconClass: "text-block-text",
  badgeClass: "bg-transparent text-block-text",
  ringClass: "ring-line2",
  tintClass: "bg-block/[0.04]",
  textClass: "text-block-text",
  borderClass: "border-block/50",
  dotClass: "bg-block",
};

const OVERDUE: PostStatusStyle = {
  key: "overdue",
  labelKey: "post_status.overdue",
  defaultLabel: "overdue",
  Icon: AlertCircle,
  iconClass: "text-block-text",
  badgeClass: "bg-transparent text-block-text",
  ringClass: "ring-line2",
  tintClass: "bg-block/[0.04]",
  textClass: "text-block-text",
  borderClass: "border-block/50",
  dotClass: "bg-block",
};

// A reminder the user gave up on (past due, never published). Muted/neutral
// like cancelled, but its own glyph so the record reads honestly.
const SKIPPED: PostStatusStyle = {
  key: "skipped",
  labelKey: "post_status.skipped",
  defaultLabel: "skipped",
  Icon: SkipForward,
  iconClass: "text-faint",
  badgeClass: "bg-transparent text-faint",
  ringClass: "ring-line2",
  tintClass: "bg-panel",
  textClass: "text-faint",
  borderClass: "border-line2",
  dotClass: "bg-[var(--idle)]",
};

// A failed attempt whose account got the post later: history,
// muted like skipped, with the failure's glyph so the record reads honestly.
const SUPERSEDED: PostStatusStyle = {
  ...SKIPPED,
  key: "superseded",
  labelKey: "post_status.superseded",
  defaultLabel: "posted later",
  Icon: AlertCircle,
};

const BY_STATUS: Record<ScheduledPostStatus, PostStatusStyle> = {
  pending: SCHEDULED,
  publishing: POSTING,
  published: POSTED,
  failed: ERROR,
  cancelled: CANCELLED,
  skipped: SKIPPED,
  reminded: REMINDED,
  superseded: SUPERSEDED,
};

/**
 * A delivery refused because a gallery file on it was deleted
 * (`failure_code` media_unavailable) reads "Needs new media": re-attaching and
 * retrying fixes it. The one label for it — the card cap and every account chip.
 */
export const NEEDS_NEW_MEDIA = { id: "calendar.card.status_needs_media", defaultMessage: "Needs new media" } as const;

export function needsNewMedia(status: string | null | undefined, failureCode: string | null | undefined): boolean {
  return status === "failed" && failureCode === "media_unavailable";
}

const NEEDS_MEDIA: PostStatusStyle = {
  ...ERROR,
  labelKey: NEEDS_NEW_MEDIA.id,
  defaultLabel: NEEDS_NEW_MEDIA.defaultMessage,
};

/**
 * Resolve a scheduled post's status into the unified display style.
 *
 * Two optional refinements of a still-`pending` post:
 *  - `overdue` (a reminder post past its scheduled time) upgrades it to "overdue".
 *  - `mode === "reminder"` (manual publish, not yet due) shows it as "reminder"
 *    rather than the auto-publishing "scheduled". `overdue` wins when both apply.
 * A failed one with `failureCode` media_unavailable reads "Needs new media".
 */
export function resolvePostStatus(
  status: ScheduledPostStatus,
  overdue?: boolean,
  mode?: ScheduledPostMode,
  failureCode?: string | null
): PostStatusStyle {
  if (needsNewMedia(status, failureCode)) return NEEDS_MEDIA;
  if (status === "pending") {
    if (overdue) return OVERDUE;
    if (mode === "reminder") return REMINDER;
  }
  return BY_STATUS[status] ?? SCHEDULED;
}

/** Convenience: just the full-card border color for a status. */
export function postStatusBorderClass(
  status: ScheduledPostStatus,
  overdue?: boolean,
  mode?: ScheduledPostMode
): string {
  return resolvePostStatus(status, overdue, mode).borderClass;
}

/** Convenience: just the light card background tint for a status. */
export function postStatusTintClass(
  status: ScheduledPostStatus,
  overdue?: boolean,
  mode?: ScheduledPostMode
): string {
  return resolvePostStatus(status, overdue, mode).tintClass;
}
