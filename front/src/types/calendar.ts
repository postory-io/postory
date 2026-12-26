// front/src/types/calendar.ts
import type { MediaPreview, ReplyTarget } from "./post";
import type { McpClientKind } from "@/types/mcpClient";
import type { PostLabel } from "@/types/postLabel";
import type { DeliveryStage, NextPart } from "@/types/scheduled-post";
import type { components } from "@/types/api.generated";

/** A post placed on the Calendar timeline (one row per account). */
export interface CalendarPostItem {
  type: "post";
  /** ScheduledPost id. */
  id: string;
  postId: string;
  date: string;                 // "YYYY-MM-DD" (local, from publishedAt, else scheduledAt)
  startTime: string | null;     // "HH:MM:SS" (local, as `date`)
  scheduledAt: string;          // ISO: the plan, what every action reads and writes
  /** A scheduled row that went out: when it did (ISO). Its card sits there, not at the plan. */
  publishedAt?: string;
  mode: "auto" | "reminder";
  status: "pending" | "publishing" | "published" | "failed" | "cancelled" | "skipped" | "reminded" | "superseded";
  /**
   * Set ONLY for a card with no delivery: an unscheduled draft (`draft`, id
   * `draft:<postId>`, a Draft badge) or a post in the Archive (`archived`, id
   * `archived:<postId>`, shown under the Archive filter alone: it reads
   * Archived and acts as the List's archived card — never as a draft).
   * `date`/`startTime`/`scheduledAt` come from the post's event date;
   * `mode`/`status` are unused filler in this case.
   */
  postStatus?: "draft" | "archived";
  /**
   * A draft whose Publish now reached no account and still waits on the user:
   * All shows its Failed card instead, the Drafts filter keeps this one.
   */
  draftFailed?: boolean;
  contentPreview: string;
  isThread: boolean;
  /** Why a failed post failed, as its code — worded by `scheduledFailureMessage`. */
  failureCode: string | null;
  /** Why the platform refused the media, beside `client_error` — worded with it. */
  mediaReason: string | null;
  /**
   * Thread parts of this delivery already live on the platform. Only ever > 0
   * on a failed row, and it decides whether the row may be deleted: those parts
   * have no other record, so the API refuses to remove such a row.
   * Absent on draft cards, which have no delivery.
   */
  publishedPartCount?: number;
  platformPostUrl: string | null;
  /** First media item across all parts, for the card thumbnail; null if none. */
  previewMedia: MediaPreview | null;
  socialConnectionId: string;
  socialConnectionPlatform: string | null;
  socialConnectionUsername: string | null;
  /** The account's name: its label where it has no @handle (a Telegram chat). */
  socialConnectionDisplayName?: string | null;
  socialConnectionAvatarUrl: string | null;
  /**
   * Set ONLY when this delivery is frozen on copy the user approved in an AI
   * app. `contentPreview` and `isThread` above then describe that snapshot
   * rather than the live draft (`lib/approvedDelivery.ts`), which is invisible
   * without a marker: the card showed approved text with nothing saying where
   * it came from, so editing the draft looked like it would change the send.
   *
   * Absent/null on every web-created row and on draft cards, where the draft IS
   * what goes out.
   */
  approvedDelivery?: CalendarApprovedDelivery | null;
  /**
   * Set only when the post behind this item answers a reply the user received
   * on X. The key is absent otherwise, so an ordinary item's shape is
   * unchanged — and the card can say "Replying to @someone" before its inline
   * Publish now sends what reads as a stand-alone post.
   */
  replyTo?: ReplyTarget | null;
  /** The post's labels (chips on the card); absent when it has none. */
  labels?: PostLabel[];
  /**
   * Who wrote the post (its own `created_via`, else its delivery's): `mcp` / `api` / `repeat` get the
   * card's source badge, `web` and the rest none. Absent on draft cards.
   */
  createdVia?: string | null;
  /** The agent behind an `mcp` / `api` row, when its grant resolves. */
  clientKind?: McpClientKind | null;
  clientLabel?: string | null;
  /** Deleted from its platform: "Deleted from X" in place of "Posted", no link. */
  platformDeleted?: boolean;
  /** A TikTok upload delivered to the creator's TikTok inbox: "Sent to your TikTok inbox", no link. */
  tiktokInbox?: boolean;
  /** A `publishing` upload the network takes over several runs: what it waits on (`transferStageMessage`). */
  deliveryStage?: DeliveryStage;
  /** A `publishing` thread part-way out, its next part waiting for its delay; on a `published` post, the comment added to it. */
  nextPart?: NextPart;
  /**
   * The delivery recorded a platform post id, so it can be deleted there. Absent
   * on a reminder the user marked published by hand: no id, nothing to
   * delete, so "Delete from …" is not offered.
   */
  hasPlatformIds?: true;
  /**
   * A "Publish now" delivery (a `publish_tasks` row), shown in History beside
   * the scheduled rows (D02). `id` is `direct:<publishTaskId>`: no schedule
   * action applies, only open, duplicate, view and delete from the platform.
   */
  delivery?: "direct";
  /** A repeating series' origin: its interval (`1d`…`1m`) and optional end. */
  repeatInterval?: string | null;
  repeatUntil?: string | null;
  /**
   * Every attachment the card's media block draws: part 1's, or the first part
   * that has any. Absent when the post has none (then `previewMedia` is null).
   */
  media?: CalendarMedia[];
  /** A thread's part count, set only when it has more than one part. */
  partCount?: number;
  /**
   * The kind of post it sends where its network has several (catalog
   * `post_types`: an Instagram reel, story, carousel): the card's badge and
   * the peek's frame. Absent on a network with one kind.
   */
  postType?: string;
  /**
   * The title the account's settings give the post where its kind has one
   * (catalog `title_field`: a YouTube video's, a Pin's) — what a card with no
   * text reads as. Drafts only: a scheduled row carries no settings.
   */
  title?: string;
  /**
   * The post's latest client review: the card's approval
   * badge, on a draft and on a scheduled row alike.
   */
  clientReview?: components["schemas"]["ClientReviewSummary"];
  /**
   * Set only on a GROUP item (`lib/calendarGroups.ts`): the rows of one post at
   * one time, one per account. The item's own fields are the first row's, its
   * status the group's worst; actions that act on one account read the rows.
   */
  rows?: CalendarPostItem[];
}

/** One attachment as a calendar card draws it. */
export interface CalendarMedia extends MediaPreview {
  /** An animated GIF: the card tags it. */
  gif?: true;
  /** A video's or an audio file's length, when it could be read. */
  durationSeconds?: number;
  /** An audio file's name: its tile has no picture to say what it is. */
  name?: string;
  coverTimestampMs?: number;
  /** A TikTok photo delivery's cover: the card marks it, in its delivered place. */
  cover?: true;
  /** As displayed, when known (videos): portrait media is centred, never stretched. */
  width?: number;
  height?: number;
}

/**
 * The little a calendar card needs to mark a frozen delivery.
 *
 * Deliberately not the whole `ApprovedDelivery`: the approved copy itself
 * already rides on `contentPreview`, and a timeline item stays a summary of a
 * row rather than a second copy of it. Its mere presence is the frozen flag.
 */
export interface CalendarApprovedDelivery {
  /**
   * Who the user approved through — an AI app or an API key — and
   * its name; null when the grant no longer resolves to one — then the marker
   * says "an AI app" rather than invent one.
   */
  clientKind: McpClientKind | null;
  clientLabel: string | null;
  /** The row's `created_via`; "web" (a TikTok confirmation) gets no marker. */
  source?: string | null;
}

/**
 * What an inline post action just changed, reported by the card's `onChanged`
 * so a feed can repaint the row IMMEDIATELY instead of waiting for its refetch.
 *
 * The refetch still runs and stays the source of truth; this only closes the
 * window in between, which on a loaded calendar (the List feed re-fetches its
 * whole loaded range, while its infinite scroll is walking the same endpoints)
 * is long enough to read as "nothing happened — I had to reload".
 */
export interface CalendarPostPatch {
  /** ScheduledPost id — the card's `item.id`. */
  id: string;
  /** New status for the row, when it stays on the timeline. */
  status?: CalendarPostItem["status"];
  /** The row left the scheduled feed entirely (deleted, or moved to Drafts). */
  removed?: boolean;
}
