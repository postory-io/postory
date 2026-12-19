import type { IntlShape } from "react-intl";

import { platformName } from "@/lib/platformNames";

/** A platform's proper name for a sentence ("Could not reach Threads"): the catalog's, so every network has one. */
export { platformName };

/**
 * What a connection's last sync could not do, in the user's language.
 *
 * The back writes `processing_error` (English, kept for its own readers) and
 * `processing_error_code`: one stable code, or several comma-joined when it
 * shows several warnings together. Every code it can write is in
 * `back/app/services/connection_processing_issue.py` — add one there and here
 * in the same change. An unknown code, and `internal` (an unexpected exception,
 * whose text is diagnostic), read as a generic message; the stored text is used
 * only when there is no code at all (a row written before codes existed).
 */
export interface ProcessingIssueSource {
  platform: string;
  processing_status?: string | null;
  processing_error?: string | null;
  processing_error_code?: string | null;
}

export function processingIssueText(
  intl: IntlShape,
  connection: ProcessingIssueSource,
): string | null {
  const codes = (connection.processing_error_code ?? "")
    .split(",")
    .map((c) => c.trim())
    .filter(Boolean);
  if (codes.length === 0) return connection.processing_error || null;

  const platform = platformName(connection.platform);
  const parts: string[] = [];
  for (const code of codes) {
    const text =
      codeMessage(intl, code, platform) ??
      genericMessage(intl, connection.processing_status);
    if (!parts.includes(text)) parts.push(text);
  }
  return parts.join(" ");
}

/**
 * Only the words of the connection's KNOWN codes, or null when none has its own
 * message — for a surface that keeps its own generic line otherwise (the card's
 * failed-analysis notice: a suspended X account reads why).
 */
export function knownProcessingIssueText(
  intl: IntlShape,
  connection: ProcessingIssueSource,
): string | null {
  const platform = platformName(connection.platform);
  const parts: string[] = [];
  for (const code of (connection.processing_error_code ?? "").split(",")) {
    const text = code.trim() ? codeMessage(intl, code.trim(), platform) : null;
    if (text && !parts.includes(text)) parts.push(text);
  }
  return parts.length ? parts.join(" ") : null;
}

function genericMessage(intl: IntlShape, status: string | null | undefined): string {
  return status === "error"
    ? intl.formatMessage({
        id: "connectors.processing_issue.generic_error",
        defaultMessage:
          "Something went wrong while reading this channel. Try again in a few minutes.",
      })
    : intl.formatMessage({
        id: "connectors.processing_issue.generic_warning",
        defaultMessage: "Some of this channel's data could not be refreshed on the last sync.",
      });
}

/** The message for one known code, or null (unknown, or `internal`). */
export function codeMessage(intl: IntlShape, code: string, platform: string): string | null {
  switch (code) {
    case "analysis_interrupted":
      return intl.formatMessage({
        id: "connectors.processing_issue.analysis_interrupted",
        defaultMessage:
          "Channel setup was interrupted before it finished. Tap Try again to restart it, or continue and build the writing profile later.",
      });
    case "x_user_unavailable":
      return intl.formatMessage({
        id: "connectors.processing_issue.x_user_unavailable",
        defaultMessage:
          "X isn't showing this channel's posts publicly (it may be suspended, restricted or protected).",
      });
    case "x_user_unavailable_stale":
      return intl.formatMessage({
        id: "connectors.processing_issue.x_user_unavailable_stale",
        defaultMessage:
          "X isn't showing this channel's posts publicly (it may be suspended, restricted or protected). Showing your last successful sync.",
      });
    case "x_posts_fetch_failed_empty":
      return intl.formatMessage({
        id: "connectors.processing_issue.x_posts_fetch_failed_empty",
        defaultMessage:
          "Could not fetch your posts from X right now. Try again in a few minutes, or reconnect if the issue persists.",
      });
    case "x_posts_fetch_failed_stale":
      return intl.formatMessage({
        id: "connectors.processing_issue.x_posts_fetch_failed_stale",
        defaultMessage:
          "Could not fetch fresh posts from X right now. Showing your last successful sync — try again in a few minutes, or reconnect if the issue persists.",
      });
    case "x_posts_partial_user_unavailable":
      return intl.formatMessage({
        id: "connectors.processing_issue.x_posts_partial_user_unavailable",
        defaultMessage:
          "X stopped showing this channel's posts partway (it may be suspended, restricted or protected). Connector Insights updates only after a complete sync.",
      });
    case "x_posts_partial":
      return intl.formatMessage({
        id: "connectors.processing_issue.x_posts_partial",
        defaultMessage:
          "X returned only part of your posts. Connector Insights updates only after a complete sync; try again in a few minutes.",
      });
    case "x_replies_stale":
      return intl.formatMessage({
        id: "connectors.processing_issue.x_replies_stale",
        defaultMessage:
          "Could not refresh your X replies right now. Showing your last synced ones.",
      });
    case "threads_token_expired":
      return intl.formatMessage({
        id: "connectors.processing_issue.threads_token_expired",
        defaultMessage: "Threads authorization expired. Please reconnect your channel.",
      });
    case "threads_followers_stale":
      return intl.formatMessage({
        id: "connectors.processing_issue.threads_followers_stale",
        defaultMessage:
          "Could not refresh your Threads follower count. Follower-based numbers, like engagement rate, may be out of date.",
      });
    case "threads_posts_fetch_failed_empty":
      return intl.formatMessage({
        id: "connectors.processing_issue.threads_posts_fetch_failed_empty",
        defaultMessage:
          "Could not fetch fresh posts from Threads right now. Try again in a few minutes, or reconnect if the issue persists.",
      });
    case "threads_posts_fetch_failed_stale":
      return intl.formatMessage({
        id: "connectors.processing_issue.threads_posts_fetch_failed_stale",
        defaultMessage:
          "Could not fetch fresh posts from Threads right now. Showing your last successful sync — try again in a few minutes.",
      });
    case "threads_post_insights_partial":
      return intl.formatMessage({
        id: "connectors.processing_issue.threads_post_insights_partial",
        defaultMessage:
          "Some Threads post insights could not be refreshed. Reach is shown as inconclusive if required view data is missing.",
      });
    case "threads_reply_metrics_partial":
      return intl.formatMessage({
        id: "connectors.processing_issue.threads_reply_metrics_partial",
        defaultMessage:
          "Some Threads reply metrics could not be refreshed. Their last available values are shown where possible.",
      });
    case "threads_replies_partial":
      return intl.formatMessage({
        id: "connectors.processing_issue.threads_replies_partial",
        defaultMessage:
          "Could not fully refresh Threads replies. Your saved replies may be incomplete.",
      });
    case "threads_replies_failed":
      return intl.formatMessage({
        id: "connectors.processing_issue.threads_replies_failed",
        defaultMessage:
          "Could not refresh Threads replies. Your saved replies may be out of date.",
      });
    case "bluesky_posts_fetch_failed":
      return intl.formatMessage({
        id: "connectors.processing_issue.bluesky_posts_fetch_failed",
        defaultMessage: "Could not fetch fresh posts from Bluesky.",
      });
    case "bluesky_posts_partial":
      return intl.formatMessage({
        id: "connectors.processing_issue.bluesky_posts_partial",
        defaultMessage:
          "Bluesky returned a fresh but partial post snapshot; your prior complete Connector Insights cache was kept.",
      });
    case "bluesky_profile_stale":
      return intl.formatMessage({
        id: "connectors.processing_issue.bluesky_profile_stale",
        defaultMessage: "Bluesky profile counts could not be refreshed.",
      });
    case "connect_cancelled":
      return intl.formatMessage({
        id: "connectors.processing_issue.connect_cancelled",
        defaultMessage: "The first data refresh was cancelled.",
      });
    case "connect_failed":
      return intl.formatMessage({
        id: "connectors.processing_issue.connect_failed",
        defaultMessage: "The first data refresh failed unexpectedly. Try again.",
      });
    case "connect_user_unavailable":
      return intl.formatMessage({
        id: "connectors.processing_issue.connect_user_unavailable",
        defaultMessage:
          "X isn't showing this channel's posts publicly — it may be protected or restricted.",
      });
    case "connect_account_suspended":
      return intl.formatMessage({
        id: "connectors.processing_issue.connect_account_suspended",
        defaultMessage:
          "X has suspended this account — Postory can't read or post for it until X lifts the suspension.",
      });
    case "connect_token_expired":
      return intl.formatMessage(
        {
          id: "connectors.processing_issue.connect_token_expired",
          defaultMessage: "{platform} needs to be reconnected.",
        },
        { platform },
      );
    case "connect_fetch_failed":
      return intl.formatMessage(
        {
          id: "connectors.processing_issue.connect_fetch_failed",
          defaultMessage: "Could not fetch this channel's posts from {platform}.",
        },
        { platform },
      );
    case "connect_streams_failed":
      return intl.formatMessage(
        {
          id: "connectors.processing_issue.connect_streams_failed",
          defaultMessage: "Some of this channel's data could not be fetched from {platform} this time.",
        },
        { platform },
      );
    case "connect_at_capacity":
      return intl.formatMessage({
        id: "connectors.processing_issue.connect_at_capacity",
        defaultMessage: "X is temporarily unavailable. Please try again shortly.",
      });
    case "connect_plan_limit":
      return intl.formatMessage({
        id: "connectors.processing_issue.connect_plan_limit",
        defaultMessage: "This channel cannot be analysed on your current plan.",
      });
    case "connect_start_failed":
      return intl.formatMessage({
        id: "connectors.processing_issue.connect_start_failed",
        defaultMessage: "Could not start the first data refresh for this channel. Please try again.",
      });
    case "connect_import_running":
      return intl.formatMessage({
        id: "connectors.processing_issue.connect_import_running",
        defaultMessage:
          "A data refresh is already running for this channel. Wait for it to finish, then try again.",
      });
    default:
      return null;
  }
}
