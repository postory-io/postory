import {
  AlarmClock,
  Archive,
  Ban,
  BellRing,
  CalendarCheck,
  CircleAlert,
  CircleCheck,
  FileText,
  ImageOff,
  Inbox,
  LoaderCircle,
  SkipForward,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import type { IntlShape } from "react-intl";
import { platformName } from "@/lib/platformNames";
import { scheduledFailureMessage, stoppedPartwayMessage } from "@/components/post/publishFailureMessage";
import type { CalendarPostItem } from "@/types/calendar";
import { NEEDS_NEW_MEDIA, needsNewMedia } from "@/lib/postStatusStyle";
import { commentAtMessage, deliveryStageMessage, nextPartAtMessage } from "@/components/post/publishing/threadWait";

/**
 * A card's status as its icon says it: one icon, one colour and one word
 * (its hint) each, so a draft and a scheduled post are told apart at a
 * glance. A group card carries its worst row's status (`toGroupItem`).
 */
export type CardStatusKind =
  | "draft"
  | "scheduled"
  | "reminder"
  | "tiktokInbox"
  | "publishing"
  | "published"
  | "failed"
  | "overdue"
  | "cancelled"
  | "skipped"
  | "superseded"
  | "deleted"
  | "archived";

export type CardStatusRow = Pick<CalendarPostItem, "status" | "mode" | "platformDeleted" | "tiktokInbox">
  & Partial<Pick<CalendarPostItem, "postStatus">>;

/** A calendar card in the Archive reads Archived (its `status` is filler), whatever `isDraft` says. */
export function cardStatusKind(row: CardStatusRow, isDraft: boolean, overdue: boolean): CardStatusKind {
  if (row.postStatus === "archived") return "archived";
  if (isDraft) return "draft";
  if (row.platformDeleted) return "deleted";
  switch (row.status) {
    case "pending":
      if (overdue) return "overdue";
      return row.mode === "reminder" ? "reminder" : "scheduled";
    case "reminded":
      return "reminder";
    case "publishing":
      return "publishing";
    case "published":
      // A TikTok upload is delivered once it is in the creator's TikTok inbox.
      return row.tiktokInbox ? "tiktokInbox" : "published";
    case "failed":
      return "failed";
    case "cancelled":
      return "cancelled";
    case "superseded":
      return "superseded";
    default:
      return "skipped";
  }
}

/**
 * Each status's icon and its colour, palette tokens only (`globals.css`;
 * `cardStatus.test.ts` proves every colour at 3:1 on the card in light and
 * dark): Scheduled the calendar's lime, Reminder and Overdue amber,
 * Publishing teal, Published and the TikTok inbox green, Failed red, Draft
 * and the settled ends (Cancelled, Skipped, Deleted, Archived) the quiet grey.
 */
export const STATUS_ICON: Record<CardStatusKind, { icon: LucideIcon; color: string }> = {
  draft: { icon: FileText, color: "var(--faint)" },
  scheduled: { icon: CalendarCheck, color: "var(--spot-text)" },
  reminder: { icon: BellRing, color: "var(--wait-text)" },
  tiktokInbox: { icon: Inbox, color: "var(--run-text)" },
  publishing: { icon: LoaderCircle, color: "var(--spot-2-text)" },
  published: { icon: CircleCheck, color: "var(--run-text)" },
  failed: { icon: CircleAlert, color: "var(--block-text)" },
  overdue: { icon: AlarmClock, color: "var(--wait-text)" },
  cancelled: { icon: Ban, color: "var(--faint)" },
  skipped: { icon: SkipForward, color: "var(--faint)" },
  // A failed attempt the account got later: the failure's glyph, the settled grey.
  superseded: { icon: CircleAlert, color: "var(--faint)" },
  deleted: { icon: Trash2, color: "var(--faint)" },
  archived: { icon: Archive, color: "var(--faint)" },
};

/** A failed delivery whose gallery file was deleted: re-attach, then retry. */
export const NEEDS_MEDIA_ICON: LucideIcon = ImageOff;

/** The red count of a failure (the status switch's alarm): white on the failure red, 4.5:1 in both themes. */
export const FAILED_FILL = { background: "var(--block-text)", color: "var(--background)" } as const;

const WORD: Record<CardStatusKind, { id: string; defaultMessage: string }> = {
  draft: { id: "post_status.draft", defaultMessage: "Draft" },
  scheduled: { id: "post_status.scheduled", defaultMessage: "scheduled" },
  reminder: { id: "post_status.reminder", defaultMessage: "reminder" },
  // The short word; the icon's hint and the badges say "Sent to your TikTok inbox".
  tiktokInbox: { id: "calendar.card.status_tiktok_inbox", defaultMessage: "Sent to inbox" },
  publishing: { id: "post_status.posting", defaultMessage: "publishing" },
  published: { id: "post_status.posted", defaultMessage: "published" },
  failed: { id: "calendar.card.status_failed", defaultMessage: "Failed" },
  overdue: { id: "post_status.overdue", defaultMessage: "overdue" },
  cancelled: { id: "post_status.cancelled", defaultMessage: "cancelled" },
  skipped: { id: "post_status.skipped", defaultMessage: "skipped" },
  superseded: { id: "post_status.superseded", defaultMessage: "posted later" },
  deleted: { id: "calendar.card.status_deleted", defaultMessage: "Deleted" },
  archived: { id: "post_status.archived", defaultMessage: "archived" },
};

/** The status word, capitalised ("Scheduled", "Published"). A
 * delivery that failed because its gallery file was deleted (`media_unavailable`)
 * reads "Needs new media": re-attaching and retrying fixes it. */
export function cardStatusWord(kind: CardStatusKind, intl: IntlShape, failureCode?: string | null): string {
  const raw = needsNewMedia(kind, failureCode) ? intl.formatMessage(NEEDS_NEW_MEDIA) : intl.formatMessage(WORD[kind]);
  return raw.charAt(0).toUpperCase() + raw.slice(1);
}

type StatusTitleRow = Pick<
  CalendarPostItem,
  "failureCode" | "mediaReason" | "socialConnectionPlatform" | "status" | "publishedPartCount"
> & Partial<Pick<CalendarPostItem, "deliveryStage" | "nextPart">>;

/**
 * The status in full, the icon's hint and label: why it failed, which
 * platform deleted it, a TikTok inbox, a thread that stopped partway or waits
 * for its next part, what an
 * upload the network takes over several runs waits on; else the word alone.
 */
export function cardStatusTitle(kind: CardStatusKind, row: StatusTitleRow, intl: IntlShape): string {
  const word = cardStatusWord(kind, intl, row.failureCode);
  if (kind === "failed") return `${word} · ${scheduledFailureMessage(row.failureCode, row.mediaReason, intl.formatMessage)}`;
  if (kind === "superseded") {
    return intl.formatMessage({ id: "calendar.card.status_superseded", defaultMessage: "Failed, then posted later on this account" });
  }
  if (kind === "deleted") {
    return intl.formatMessage(
      { id: "calendar.post_card.deleted_from_platform", defaultMessage: "Deleted from {platform}" },
      { platform: platformName(row.socialConnectionPlatform, "account") },
    );
  }
  if (kind === "tiktokInbox") return intl.formatMessage({ id: "tiktok.review.done_inbox", defaultMessage: "Sent to your TikTok inbox" });
  if (kind === "publishing" && row.nextPart) return nextPartAtMessage(intl, row.nextPart);
  if (kind === "published" && row.nextPart) return `${word} · ${commentAtMessage(intl, row.nextPart)}`;
  const stage = kind === "publishing" ? deliveryStageMessage(intl, row.deliveryStage, row.socialConnectionPlatform) : null;
  if (stage) return `${word} · ${stage}`;
  return [word, stoppedPartwayMessage(row, intl.formatMessage)].filter(Boolean).join(" · ");
}
