import type { IntlShape } from "react-intl";

import { resolveClient } from "@/components/mcp/clientIdentity";
import { cloudFailureMessage, mediaRejectionReason } from "@/components/post/publishFailureMessage";
import { autoPlugReason } from "@/components/post/autoPlug";
import type { Notification } from "@/types/notification";

import { num, str, toolLabel, type NotificationCopy, type Params } from "@/components/notifications/copyParts";
import { saleCopy, saleFailureReason } from "@/components/notifications/saleCopy";

/**
 * A notification's title and body in the viewer's locale.
 *
 * The back stores English `title`/`body` on every row (Telegram and the admin
 * views read them) and, beside them, `data.i18n = { key, params }`: the facts
 * that text was worded from (`back/app/services/notifications.py` → `i18n`).
 * This maps each key to its messages. A row without `i18n` (written
 * before it existed) or with a key or params this does not know returns null,
 * and the row shows its stored text.
 *
 * Every message is a literal `intl.formatMessage({ id, defaultMessage }, values)`
 * so `locales/callSites.test.ts` can check it against the catalogues.
 */
export type { NotificationCopy };

/** `data.i18n`, or null when the row has none (a legacy row). */
export function readCopyKey(data: Notification["data"]): { key: string; params: Params } | null {
  const raw = (data as { i18n?: unknown } | null)?.i18n;
  if (!raw || typeof raw !== "object") return null;
  const { key, params } = raw as { key?: unknown; params?: unknown };
  if (typeof key !== "string" || !key) return null;
  return { key, params: params && typeof params === "object" ? (params as Params) : {} };
}

/** A moment as "May 16, 9:00 AM" (the language's own clock) in `timeZone` (the reader's own when absent or unknown). */
function momentLabel(iso: string | null, intl: IntlShape, timeZone?: string | null): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  const options = { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" } as const;
  if (timeZone) {
    try {
      new Intl.DateTimeFormat("en", { timeZone });
      return intl.formatDate(date, { ...options, timeZone });
    } catch {
      // An unknown zone name: the reader's own zone below.
    }
  }
  return intl.formatDate(date, options);
}

/**
 * The row's handle with its network's own prefix ("@me", a Facebook Page's
 * bare name: the catalog's `handle_prefix`, sent by the back as
 * `handle_prefix`); a row written before the back sent it was always "@".
 * Null without a handle.
 */
function account(p: Params): string | null {
  const handle = str(p.handle);
  if (!handle) return null;
  const prefix = typeof p.handle_prefix === "string" ? p.handle_prefix : "@";
  return `${prefix}${handle.replace(/^@/, "")}`;
}

/** "@handle", else the platform, else "your account" — the account a row is about. */
function who(p: Params, intl: IntlShape): string {
  const handle = account(p);
  if (handle) return handle;
  return (
    str(p.platform) ??
    intl.formatMessage({ id: "notifications.copy.who.your_account", defaultMessage: "your channel" })
  );
}

/**
 * The reason a publish failed, from its code — the same sentences as the back's `alert_reason`.
 * A reply (`reply`, the back's structured fact) is named one where the sentence would say "post".
 */
function publishFailureReason(code: string | null, platform: string, intl: IntlShape, reply = false): string {
  const sale = saleFailureReason(code, intl);
  if (sale) return sale;
  switch (code) {
    case "auth":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.auth", defaultMessage: "{platform} stopped accepting posts from Postory for this channel." }, { platform });
    case "x_reauth_required":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.x_reauth_required", defaultMessage: "X sign-in was upgraded to a more secure version." });
    case "reply_permission":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.reply_permission", defaultMessage: "Postory has no permission to post thread replies for this channel." });
    case "connection_missing":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.connection_missing", defaultMessage: "This channel is no longer connected to Postory." });
    case "account_restricted":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.account_restricted", defaultMessage: "{platform} isn't letting this channel post right now. Reconnecting won't help, so check the account on the platform." }, { platform });
    case "client_error":
      return reply
        ? intl.formatMessage({ id: "notifications.copy.post_failed.reason.client_error_reply", defaultMessage: "{platform} rejected this reply. Check its text." }, { platform })
        : intl.formatMessage({ id: "notifications.copy.post_failed.reason.client_error", defaultMessage: "{platform} rejected this post. Check its text and media." }, { platform });
    case "rate_limited":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.rate_limited", defaultMessage: "{platform}'s posting limit was reached. Wait a while before republishing." }, { platform });
    case "retries_exhausted":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.retries_exhausted", defaultMessage: "{platform} didn't respond after several tries." }, { platform });
    case "outcome_unconfirmed":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.outcome_unconfirmed", defaultMessage: "{platform} didn't confirm whether the post went out. Check the account before you publish it again." }, { platform });
    case "internal_error":
    case "reaped":
    case "dispatch_failed":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.internal_error", defaultMessage: "Publishing stopped on our side." });
    case "ai_app_not_authorized":
    case "ai_app_revoked":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.ai_app", defaultMessage: "The AI agent that sent this post may no longer publish. Approve it again in Postory." });
    case "reply_paced":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.reply_paced", defaultMessage: "This reply was held back to keep replies paced." });
    case "channel_paused":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.channel_paused", defaultMessage: "This channel was paused when the post was due. Bring the channel back, then publish this post again." });
    case "unsupported_platform":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.unsupported_platform", defaultMessage: "Postory can't publish to this platform." });
    case "media_unavailable":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.media_unavailable", defaultMessage: "An image or video on this post was removed before it went out. Re-attach it and publish again." });
    default:
      return reply
        ? intl.formatMessage({ id: "notifications.copy.post_failed.reason.unknown_reply", defaultMessage: "The reply wasn't sent." })
        : intl.formatMessage({ id: "notifications.copy.post_failed.reason.unknown", defaultMessage: "The post didn't go out." });
  }
}

/**
 * Why a comment added to a live post did not go out (`comment`, the back's `_comment_reason`): the post is
 * out, so no sentence may read as its failure. Null: the reason names the channel alone and stands for both.
 */
function commentFailureReason(code: string | null, platform: string, intl: IntlShape): string | null {
  switch (code) {
    case "auth":
    case "x_reauth_required":
    case "reply_permission":
    case "connection_missing":
    case "account_restricted":
    case "retries_exhausted":
      return null;
    case "client_error":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.client_error_comment", defaultMessage: "{platform} rejected this comment. Check its text." }, { platform });
    case "rate_limited":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.rate_limited_comment", defaultMessage: "{platform}'s posting limit was reached. Wait a while before you add it again." }, { platform });
    case "ai_app_not_authorized":
    case "ai_app_revoked":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.ai_app_comment", defaultMessage: "The AI agent that added this comment may no longer publish." });
    case "channel_paused":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.channel_paused_comment", defaultMessage: "This channel was paused when the comment was due." });
    case "outcome_unconfirmed":
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.outcome_unconfirmed_comment", defaultMessage: "{platform} didn't confirm whether the comment went out. Check the post there before you add it again." }, { platform });
    default:
      return intl.formatMessage({ id: "notifications.copy.post_failed.reason.unknown_comment", defaultMessage: "The comment didn't go out." });
  }
}

/** A comment added to a post that went out, and did not itself. */
function commentFailed(p: Params, platform: string, intl: IntlShape): NotificationCopy {
  const handle = account(p);
  const code = str(p.failure_code);
  const reason = commentFailureReason(code, platform, intl) ?? publishFailureReason(code, platform, intl);
  return {
    title: handle
      ? intl.formatMessage({ id: "notifications.copy.post_failed.title_comment_handle", defaultMessage: "Your comment under a post on {handle} ({platform}) wasn't sent" }, { handle, platform })
      : intl.formatMessage({ id: "notifications.copy.post_failed.title_comment", defaultMessage: "Your comment under a post on {platform} wasn't sent" }, { platform }),
    body: `${reason} ${p.fix === "reconnect"
      ? intl.formatMessage({ id: "notifications.copy.post_failed.fix_comment_reconnect", defaultMessage: "The post itself is live. Reconnect the channel, then add the comment again." })
      : intl.formatMessage({ id: "notifications.copy.post_failed.fix_comment", defaultMessage: "The post itself is live. You can add the comment again from its menu." })}`,
  };
}

function postFailed(p: Params, intl: IntlShape): NotificationCopy | null {
  const platform = str(p.platform);
  if (!platform) return null;
  if (p.comment === true) return commentFailed(p, platform, intl);
  const handle = account(p);
  // A reply is named one, to whom it answered (the back's `reply`, from the post's reply target).
  const replyTo = account({ handle: p.reply_to, handle_prefix: p.handle_prefix });
  const title = p.reply === true
    ? replyTo
      ? intl.formatMessage({ id: "notifications.copy.post_failed.title_reply_to", defaultMessage: "Your reply to {author} on {platform} didn't send" }, { author: replyTo, platform })
      : intl.formatMessage({ id: "notifications.copy.post_failed.title_reply", defaultMessage: "Your reply on {platform} didn't send" }, { platform })
    : handle
      ? intl.formatMessage({ id: "notifications.copy.post_failed.title_handle", defaultMessage: "Your post to {handle} ({platform}) didn't publish" }, { handle, platform })
      : intl.formatMessage({ id: "notifications.copy.post_failed.title", defaultMessage: "Your post to {platform} didn't publish" }, { platform });
  const code = str(p.failure_code);
  const reply = p.reply === true;
  let reason =
    (code === "client_error" ? mediaRejectionReason(str(p.media_reason), intl.formatMessage) : null) ??
    cloudFailureMessage(code, intl.formatMessage) ??
    publishFailureReason(code, platform, intl, reply);
  const published = num(p.published_part_count) ?? 0;
  const total = num(p.part_count) ?? 0;
  if (published > 0 && total > 1) {
    reason += ` ${intl.formatMessage({ id: "notifications.copy.post_failed.parts", defaultMessage: "{published} of {total} parts were published." }, { published, total })}`;
  }
  let body = reason;
  if (p.fix === "reconnect") {
    body += ` ${intl.formatMessage({ id: "notifications.copy.post_failed.fix_reconnect", defaultMessage: "Reconnect the channel and try again." })}`;
  } else if (p.fix === "republish") {
    body += reply
      ? ` ${intl.formatMessage({ id: "notifications.copy.post_failed.fix_resend_reply", defaultMessage: "The reply is still saved — open it, fix it and send it again." })}`
      : ` ${intl.formatMessage({ id: "notifications.copy.post_failed.fix_republish", defaultMessage: "The post is still saved — fix it and republish." })}`;
  }
  return { title, body };
}

/** An Auto-plug that failed (`services/plugs/notify.py`): the post, the channel, why. */
function autoPlugFailed(p: Params, intl: IntlShape): NotificationCopy | null {
  const platform = str(p.platform);
  if (!platform) return null;
  const handle = account(p);
  const title = handle
    ? intl.formatMessage({ id: "notifications.copy.auto_plug_failed.title_handle", defaultMessage: "Auto-plug failed on {handle} ({platform})" }, { handle, platform })
    : intl.formatMessage({ id: "notifications.copy.auto_plug_failed.title", defaultMessage: "Auto-plug failed on {platform}" }, { platform });
  const reason = autoPlugReason(str(p.error_code), intl.formatMessage);
  return { title, body: `${reason.charAt(0).toUpperCase()}${reason.slice(1)}.` };
}

/** `api_key` when a key is behind the row; null for an AI app or an older row. */
function keyKind(p: Params): "api_key" | null {
  return p.client_kind === "api_key" ? p.client_kind : null;
}

function approvalPending(p: Params, intl: IntlShape): NotificationCopy {
  // A key is worded here ("API key · n8n"); older rows carry `client_name` alone.
  const kind = keyKind(p);
  const client = kind ? resolveClient({ kind, label: str(p.client_label) }, intl).label : str(p.client_name);
  const title = client
    ? intl.formatMessage({ id: "notifications.copy.mcp_approval_pending.title_client", defaultMessage: "{client} is waiting for your approval" }, { client })
    : intl.formatMessage({ id: "notifications.copy.mcp_approval_pending.title", defaultMessage: "An AI agent is waiting for your approval" });
  const account = who({ handle: p.handle, handle_prefix: p.handle_prefix }, intl);
  const count = num(p.count) ?? 1;
  const when = momentLabel(str(p.scheduled_at), intl);
  let body: string;
  if (p.kind === "replies") {
    body = count === 1
      ? intl.formatMessage({ id: "notifications.copy.mcp_approval_pending.reply_one", defaultMessage: "Waiting to send 1 reply from {who}. Nothing is sent until you approve it in Postory; then it goes out right away." }, { who: account })
      : intl.formatMessage({ id: "notifications.copy.mcp_approval_pending.replies", defaultMessage: "Waiting to send {count, plural, one {# reply} other {# replies}} from {who}. Nothing is sent until you approve it in Postory; then the first goes out right away and the rest follow about a minute apart." }, { count, who: account });
  } else if (p.kind === "bulk") {
    body = intl.formatMessage({ id: "notifications.copy.mcp_approval_pending.bulk", defaultMessage: "Waiting to schedule {count, plural, one {# post} other {# posts}} to {who}. Nothing is scheduled until you approve it in Postory." }, { count, who: account });
  } else if (p.kind === "schedule") {
    body = when
      ? intl.formatMessage({ id: "notifications.copy.mcp_approval_pending.schedule_when", defaultMessage: "Waiting to schedule a post to {who} for {when}. Nothing is scheduled until you approve it in Postory." }, { who: account, when })
      : intl.formatMessage({ id: "notifications.copy.mcp_approval_pending.schedule", defaultMessage: "Waiting to schedule a post to {who}. Nothing is scheduled until you approve it in Postory." }, { who: account });
  } else {
    body = intl.formatMessage({ id: "notifications.copy.mcp_approval_pending.publish", defaultMessage: "Waiting to publish a post to {who} now. Nothing is published until you approve it in Postory." }, { who: account });
  }
  return { title, body };
}

/** A key's scheduled post that did not go out — the back's own sentences (`notify_mcp_schedule_skipped`). */
function keyScheduleSkipped(account: string, paused: boolean, intl: IntlShape): NotificationCopy {
  return {
    title: intl.formatMessage({ id: "notifications.copy.mcp_schedule_skipped.title_api_key", defaultMessage: "Not published: scheduled API-key post to {who}" }, { who: account }),
    body: paused
      ? intl.formatMessage({ id: "notifications.copy.mcp_schedule_skipped.body_paused_api_key", defaultMessage: "API access was paused when it was due. Open the post to publish or reschedule it yourself." })
      : intl.formatMessage({ id: "notifications.copy.mcp_schedule_skipped.body_api_key", defaultMessage: "The API key that queued it no longer has permission to publish. Open the post to publish or reschedule it yourself." }),
  };
}

function autoRunFailure(p: Params, intl: IntlShape): NotificationCopy | null {
  const tool = toolLabel(p.tool, intl);
  if (!tool) return null;
  const title = intl.formatMessage({ id: "notifications.copy.auto_run_failure.title", defaultMessage: "Problem with scheduled {tool} for {who}" }, { tool, who: who(p, intl) });
  const ending =
    p.ending === "paused"
      ? intl.formatMessage({ id: "notifications.copy.auto_run_failure.paused", defaultMessage: "Automatic updates are paused until you turn them back on." })
      : p.ending === "owner_fix"
        ? intl.formatMessage({ id: "notifications.copy.auto_run_failure.owner_fix", defaultMessage: "The next scheduled run will fail the same way until this is fixed." })
        : intl.formatMessage({ id: "notifications.copy.auto_run_failure.retry", defaultMessage: "We'll try again on the next scheduled run." });
  // The run's own reason travels as the producer wrote it (no code reaches every caller).
  const reason = str(p.reason);
  return { title, body: reason ? `${reason} ${ending}` : ending };
}

/** The row's localized title and body, or null to show the stored text. */
export function notificationCopy(n: Notification, intl: IntlShape): NotificationCopy | null {
  const copy = readCopyKey(n.data);
  if (!copy) return null;
  const p = copy.params;
  // A row about plans, credits or payments: the edition that sells them words it.
  const sale = saleCopy(copy.key, p, intl);
  if (sale !== undefined) return sale;
  switch (copy.key) {
    case "post_failed":
      return postFailed(p, intl);
    case "auto_plug_failed":
      return autoPlugFailed(p, intl);
    case "post_failed_dead_connection": {
      const count = num(p.count);
      const handle = account(p);
      const platform = str(p.platform);
      if (count === null || (!handle && !platform)) return null;
      return {
        title: handle
          ? intl.formatMessage({ id: "notifications.copy.post_failed_dead_connection.title_handle", defaultMessage: "{handle} needs reconnecting" }, { handle })
          : intl.formatMessage({ id: "notifications.copy.post_failed_dead_connection.title", defaultMessage: "{platform} needs reconnecting" }, { platform }),
        body: intl.formatMessage({ id: "notifications.copy.post_failed_dead_connection.body", defaultMessage: "{count, plural, one {# scheduled post} other {# scheduled posts}} can't publish until you reconnect." }, { count }),
      };
    }
    case "mcp_publish": {
      const handle = account(p);
      // A key is no AI app: its own title, and its name worded
      // here ("API key · n8n") — older rows carry `client_name` alone.
      const kind = keyKind(p);
      const client = kind ? resolveClient({ kind, label: str(p.client_label) }, intl).label : str(p.client_name);
      if (kind) {
        return {
          title: intl.formatMessage({ id: "notifications.copy.mcp_publish.title_api_key", defaultMessage: "Published to {who} with an API key" }, { who: who(p, intl) }),
          body: intl.formatMessage({ id: "notifications.copy.mcp_publish.body_client", defaultMessage: "{client} published this post through Postory." }, { client }),
        };
      }
      return {
        title: handle
          ? intl.formatMessage({ id: "notifications.copy.mcp_publish.title_handle", defaultMessage: "An AI agent published to {handle}" }, { handle })
          : intl.formatMessage({ id: "notifications.copy.mcp_publish.title", defaultMessage: "An AI agent published to your channel" }),
        body: client
          ? intl.formatMessage({ id: "notifications.copy.mcp_publish.body_client", defaultMessage: "{client} published this post through Postory." }, { client })
          : intl.formatMessage({ id: "notifications.copy.mcp_publish.body", defaultMessage: "A connected AI agent published this post through Postory." }),
      };
    }
    case "mcp_schedule_skipped": {
      const handle = account(p);
      const kind = keyKind(p);
      if (kind) return keyScheduleSkipped(who(p, intl), p.paused === true, intl);
      return {
        title: handle
          ? intl.formatMessage({ id: "notifications.copy.mcp_schedule_skipped.title_handle", defaultMessage: "Not published: scheduled AI-app post to {handle}" }, { handle })
          : intl.formatMessage({ id: "notifications.copy.mcp_schedule_skipped.title", defaultMessage: "Not published: scheduled AI-app post to your channel" }),
        body: p.paused === true
          ? intl.formatMessage({ id: "notifications.copy.mcp_schedule_skipped.body_paused", defaultMessage: "AI access was paused when it was due. Open the post to publish or reschedule it yourself." })
          : intl.formatMessage({ id: "notifications.copy.mcp_schedule_skipped.body", defaultMessage: "The AI agent that queued it no longer has permission to publish. Open the post to publish or reschedule it yourself." }),
      };
    }
    case "mcp_reply_paced": {
      const handle = account(p);
      return {
        title: handle
          ? intl.formatMessage({ id: "notifications.copy.mcp_reply_paced.title_handle", defaultMessage: "A reply to {handle} was not sent" }, { handle })
          : intl.formatMessage({ id: "notifications.copy.mcp_reply_paced.title", defaultMessage: "A reply to your channel was not sent" }),
        body: intl.formatMessage({ id: "notifications.copy.mcp_reply_paced.body", defaultMessage: "Postory keeps replies from one channel about a minute apart, and this one was still waiting long after its turn. Open the post to send it yourself." }),
      };
    }
    case "mcp_approval_pending":
      return approvalPending(p, intl);
    case "webhook_turned_off": {
      const name = str(p.name);
      const days = num(p.days) ?? 3;
      return {
        title: name
          ? intl.formatMessage({ id: "notifications.copy.webhook_turned_off.title_name", defaultMessage: "Webhook turned off: {name}" }, { name })
          : intl.formatMessage({ id: "notifications.copy.webhook_turned_off.title", defaultMessage: "A webhook was turned off" }),
        body: intl.formatMessage({ id: "notifications.copy.webhook_turned_off.body", defaultMessage: "Postory could not deliver to this webhook for {days, plural, one {# day} other {# days}}, so it turned it off. Fix your endpoint, then turn the webhook back on." }, { days }),
      };
    }
    case "connection_auth": {
      const handle = account(p);
      const platform = str(p.platform);
      if (!handle || !platform) return null;
      return {
        title: intl.formatMessage({ id: "notifications.copy.connection_auth.title", defaultMessage: "Reconnect {platform} channel" }, { platform }),
        body: intl.formatMessage({ id: "notifications.copy.connection_auth.body", defaultMessage: "Postory can no longer access {account}. Reconnect the channel to keep using it in Postory." }, { account: handle }),
      };
    }
    case "connection_removed": {
      const platform = str(p.platform);
      if (!platform) return null;
      return {
        title: intl.formatMessage({ id: "notifications.copy.connection_removed.title", defaultMessage: "{platform} channel removed" }, { platform }),
        body: intl.formatMessage({ id: "notifications.copy.connection_removed.body", defaultMessage: "Postory's access to your {platform} channel was removed at Google, so Postory removes the channel and its data. Its scheduled posts go to Drafts. Connect it again in Channels." }, { platform }),
      };
    }
    case "scheduled_reminder": {
      const when = momentLabel(str(p.scheduled_at), intl, str(p.tz));
      if (!when) return null;
      return {
        title: intl.formatMessage({ id: "notifications.copy.scheduled_reminder.title", defaultMessage: "Time to post your reminder" }),
        body: intl.formatMessage({ id: "notifications.copy.scheduled_reminder.body", defaultMessage: "Scheduled for {when} — publish it now" }, { when }),
      };
    }
    case "auto_run_failure":
      return autoRunFailure(p, intl);
    case "feed_draft": {
      // A feed item became a draft (back/app/services/feeds/notify.py).
      const feed = str(p.feed);
      if (!feed) return null;
      const item = str(p.title) ?? "";
      const when = momentLabel(str(p.at), intl);
      return {
        title: intl.formatMessage({ id: "notifications.copy.feed_draft.title", defaultMessage: "New draft from {feed}" }, { feed }),
        body:
          p.placed === "scheduled" && when
            ? intl.formatMessage({ id: "notifications.copy.feed_draft.body_scheduled", defaultMessage: "{item} — scheduled for {when}" }, { item, when })
            : p.placed === "slot" && when
              ? intl.formatMessage({ id: "notifications.copy.feed_draft.body_slot", defaultMessage: "{item} — drafted in the slot at {when}" }, { item, when })
              : item || null,
      };
    }
    case "feed_paused": {
      const feed = str(p.feed);
      if (p.reason !== "failing" || !feed) return null;
      return {
        title: intl.formatMessage({ id: "notifications.copy.feed_paused.failing_title", defaultMessage: "Feed paused: {feed}" }, { feed }),
        body: intl.formatMessage({ id: "notifications.copy.feed_paused.failing_body", defaultMessage: "Postory could not read this feed several times in a row. Check the address, then turn it back on." }),
      };
    }
    case "repeat_paused":
      // A repeating post's copy got no delivery (back/app/services/posts/repeat.py).
      return {
        title: intl.formatMessage({ id: "notifications.copy.repeat_paused.title", defaultMessage: "A repeating post is paused" }),
        body: intl.formatMessage({ id: "notifications.copy.repeat_paused.body", defaultMessage: "Its next copy could not be scheduled and is waiting as a draft. Schedule or delete it to continue." }),
      };
    default:
      return null;
  }
}
