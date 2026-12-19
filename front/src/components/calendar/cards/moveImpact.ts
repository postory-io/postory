/**
 * What "Cancel schedule" (the whole post) will really do, read from every
 * delivery of the post.
 *
 * Pure on purpose: the confirm has to describe the server's own outcome, and
 * getting it wrong means the user accepts one thing and gets another (they did:
 * a mid-flight sibling was counted as "will be cancelled" and the dialog
 * promised Drafts while the post stayed scheduled and published anyway). It
 * reads the post as a whole, never relative to the clicked row: a group card's
 * "2 other deliveries" named nothing the user could see.
 *
 * Mirrors `rows_to_keep_clause()` + the status derivation in
 * `unschedule_post` (back/app/services/publish/cancel.py).
 */
import type { IntlShape } from "react-intl";
import { platformName, platformRank } from "@/lib/platformNames";

/** The only fields of a schedule row this needs. */
export interface MoveImpactRow {
  id: string;
  status: string;
  publishedPartCount?: number;
  socialConnectionPlatform?: string | null;
}

export interface MoveImpact {
  /** The networks (platform ids, each once) whose pending delivery stops. */
  stops: string[];
  /** A delivery that could not go out anyway (failed, nothing live) is dropped. */
  dropsFailed: boolean;
  /** A kept row is delivery history, so the post goes to Archive. */
  published: boolean;
  /** A kept row is mid-flight, so the post stays scheduled and still goes out. */
  publishing: boolean;
  /** The rows could not be read; warn without names. */
  unknown?: boolean;
}

/** Still going out: what "Cancel schedule" stops. */
export const GOING_OUT = ["pending", "reminded"];

/**
 * Rows the server keeps: `published` and `superseded` (a failure the account
 * got later) are history, `publishing` is mid-flight in the
 * publisher, and a row with live thread parts is the only record of them.
 * Everything else is deleted, and what survives decides the post's next status
 * (publishing → stays scheduled; other kept row → archived; nothing → draft).
 */
export function survivesUnschedule(row: MoveImpactRow): boolean {
  return (
    row.status === "published" ||
    row.status === "superseded" ||
    row.status === "publishing" ||
    (row.publishedPartCount ?? 0) > 0
  );
}

/** Impact of unscheduling the post, over all of its rows. */
export function moveToDraftsImpact(rows: MoveImpactRow[]): MoveImpact {
  const dropped = rows.filter((row) => !survivesUnschedule(row));
  const kept = rows.filter(survivesUnschedule);
  const stops: string[] = [];
  for (const row of dropped) {
    const platform = row.socialConnectionPlatform ?? "";
    if (GOING_OUT.includes(row.status) && !stops.includes(platform)) stops.push(platform);
  }
  return {
    // In the order the card shows its networks.
    stops: stops.sort((a, b) => platformRank(a) - platformRank(b)),
    dropsFailed: dropped.some((row) => row.status === "failed"),
    // A kept row that is not mid-flight is delivery history (published, or a
    // failed row holding live thread parts) → the post archives.
    published: kept.some((row) => row.status !== "publishing"),
    publishing: kept.some((row) => row.status === "publishing"),
  };
}

/** Something still going out stops: the act is "Cancel schedule". */
export function cancelsSchedule(impact: MoveImpact): boolean {
  return impact.stops.length > 0 || !!impact.unknown;
}

/**
 * True only when nothing would go out and nothing else changes — a post whose
 * rows were all cancelled or skipped: it returns to Drafts without asking.
 * Cancelling a schedule always asks first.
 */
export function moveIsSilent(impact: MoveImpact): boolean {
  return !cancelsSchedule(impact) && !impact.dropsFailed && !impact.published && !impact.publishing;
}

/** "X, Threads, and Bluesky": the networks a cancel stops, in a sentence. */
export function stoppedChannels(impact: MoveImpact, intl: IntlShape): string {
  const names = impact.stops.map((platform) =>
    platformName(platform, intl.formatMessage({ id: "schedule_section.account_fallback", defaultMessage: "Channel" })),
  );
  return intl.formatList([...new Set(names)], { type: "conjunction" });
}

export function moveImpactTitle(impact: MoveImpact, intl: IntlShape): string {
  if (cancelsSchedule(impact) && !impact.unknown) {
    if (impact.publishing) {
      return intl.formatMessage({
        id: "calendar.post_actions.cancel_schedule_title_publishing",
        defaultMessage: "Part of this post is publishing now",
      });
    }
    if (impact.published) {
      return intl.formatMessage({
        id: "calendar.post_actions.cancel_schedule_title_published",
        defaultMessage: "Part of this post already went out",
      });
    }
  }
  if (cancelsSchedule(impact)) {
    return intl.formatMessage({
      id: "calendar.post_actions.cancel_schedule_title",
      defaultMessage: "Cancel this post's schedule?",
    });
  }
  if (impact.publishing) {
    return intl.formatMessage({
      id: "calendar.post_actions.move_title_publishing",
      defaultMessage: "A delivery is publishing right now",
    });
  }
  if (impact.published) {
    return intl.formatMessage({
      id: "calendar.post_actions.move_title_published",
      defaultMessage: "This post already went out",
    });
  }
  return intl.formatMessage({
    id: "calendar.post_actions.move_title_drafts",
    defaultMessage: "Move the whole post to Drafts?",
  });
}

export function moveImpactBody(impact: MoveImpact, intl: IntlShape): string {
  if (impact.unknown) {
    return intl.formatMessage({
      id: "calendar.post_actions.move_body_unknown",
      defaultMessage: "This drops every queued delivery of this post, on every channel.",
    });
  }
  const cancels = cancelsSchedule(impact);
  // Mid-flight wins: the server keeps that row, so the post stays scheduled
  // and still goes out on that account.
  const where = impact.publishing
    ? cancels
      ? intl.formatMessage({
          id: "calendar.post_actions.cancel_schedule_publishing",
          defaultMessage: "The delivery already publishing can't be stopped, so the post stays scheduled.",
        })
      : intl.formatMessage({
          id: "calendar.post_actions.move_body_publishing",
          defaultMessage: "It stays scheduled and still goes out on that channel.",
        })
    : impact.published
      ? cancels
        ? intl.formatMessage({
            id: "calendar.post_actions.cancel_schedule_to_archive",
            defaultMessage: "The post moves to Archive, since part of it is already live.",
          })
        : intl.formatMessage({
            id: "calendar.post_actions.move_body_published",
            defaultMessage: "Part of it already published, so the post goes to Archive instead of Drafts.",
          })
      : intl.formatMessage({
          id: "calendar.post_actions.cancel_schedule_to_drafts",
          defaultMessage: "The post moves to Drafts with everything kept, so you can schedule it again.",
        });
  if (!cancels) return where;
  const stops = intl.formatMessage(
    { id: "calendar.post_actions.cancel_schedule_stops", defaultMessage: "It won't go out on {channels}." },
    { channels: stoppedChannels(impact, intl) },
  );
  return `${stops} ${where}`;
}

/** The confirm's button: the one name while a schedule is cancelled, else where the post lands. */
export function moveImpactAction(impact: MoveImpact, intl: IntlShape): string {
  if (cancelsSchedule(impact)) {
    return intl.formatMessage({ id: "calendar.post_actions.cancel_schedule", defaultMessage: "Cancel schedule" });
  }
  if (impact.publishing) {
    return intl.formatMessage({ id: "calendar.post_actions.drop_the_rest", defaultMessage: "Drop the rest" });
  }
  if (impact.published) {
    return intl.formatMessage({ id: "calendar.post_actions.move_to_archive", defaultMessage: "Move to Archive" });
  }
  return intl.formatMessage({ id: "calendar.post_actions.move_to_drafts", defaultMessage: "Move to Drafts" });
}
