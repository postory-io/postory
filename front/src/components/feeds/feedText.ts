import { defineMessages, type IntlShape } from "react-intl";

import { ApiError } from "@/services/api";
import type { Feed, FeedEntryStatus, FeedMode, FeedPoll, FeedStatus, FeedWaitReason } from "@/services/feeds";
import { cloudLines } from "@/lib/cloudLines";

/**
 * The words Settings → Feeds shows for the server's fixed vocabulary: modes,
 * statuses, an item's outcome, and refusal / poll error codes
 * (`ApiError.code`, never the server's English ).
 */
const modes = defineMessages({
  draft: { id: "feeds.mode.draft", defaultMessage: "Save to Drafts" },
  queue: { id: "feeds.mode.queue", defaultMessage: "Draft in the next free slot" },
  auto_publish: { id: "feeds.mode.auto_publish", defaultMessage: "Schedule automatically" },
});

const modeHints = defineMessages({
  draft: { id: "feeds.mode.draft_hint", defaultMessage: "Each new item becomes a draft you review." },
  queue: {
    id: "feeds.mode.queue_hint",
    defaultMessage: "The draft lands in the channel's next free posting slot on the calendar. Nothing goes out until you schedule it.",
  },
  auto_publish: {
    id: "feeds.mode.auto_publish_hint",
    defaultMessage: "The draft is scheduled into a free slot at least an hour ahead and publishes then, unless you cancel it.",
  },
});

const statuses = defineMessages({
  active: { id: "feeds.status.active", defaultMessage: "On" },
  off: { id: "feeds.status.off", defaultMessage: "Off" },
  paused_credits: { id: "feeds.status.paused_credits", defaultMessage: "Paused: out of credits" },
  paused_failing: { id: "feeds.status.paused_failing", defaultMessage: "Paused: can't read the feed" },
});

const entryStatuses = defineMessages({
  new: { id: "feeds.entry.new", defaultMessage: "Waiting" },
  drafting: { id: "feeds.entry.drafting", defaultMessage: "Writing…" },
  drafted: { id: "feeds.entry.drafted", defaultMessage: "Draft ready" },
  skipped: { id: "feeds.entry.skipped", defaultMessage: "Skipped" },
  failed: { id: "feeds.entry.failed", defaultMessage: "No draft" },
});

const entryErrors = defineMessages({
  seeded: { id: "feeds.entry_error.seeded", defaultMessage: "Already there when you added the feed" },
  stale: { id: "feeds.entry_error.stale", defaultMessage: "Older than two days when its turn came" },
  no_post: { id: "feeds.entry_error.no_post", defaultMessage: "Studio wrote no post for it" },
  timeout: { id: "feeds.entry_error.timeout", defaultMessage: "Studio took too long" },
  no_account: { id: "feeds.entry_error.no_account", defaultMessage: "None of the feed's channels is connected" },
  network_not_available: {
    id: "feeds.entry_error.network_not_available",
    defaultMessage: "The feed's channels are on a network not open to your account yet",
  },
  start_failed: { id: "feeds.entry_error.start_failed", defaultMessage: "Studio could not start" },
  save_refused: { id: "feeds.entry_error.save_refused", defaultMessage: "The draft could not be saved" },
  not_scheduled: { id: "feeds.entry_error.not_scheduled", defaultMessage: "Saved as a draft: no free slot to schedule it" },
  slots_off: { id: "feeds.entry_error.slots_off", defaultMessage: "Saved as a draft: posting slots are off for this channel" },
  app_disconnected: {
    id: "feeds.entry_error.app_disconnected",
    defaultMessage: "Saved as a draft: the AI app or API key that set this feed to schedule was disconnected",
  },
});

/** "Paused by your plan's account limit: @ana." — the feed's accounts over the plan's cap. */
export function pausedAccountsLabel(intl: IntlShape, names: string[]): string | null {
  return cloudLines.feedAccountsPaused?.(intl.formatMessage, intl.formatList(names, { type: "unit", style: "short" })) ?? null;
}

export function manageAccountsLabel(intl: IntlShape): string {
  return intl.formatMessage({ id: "feeds.accounts_paused_manage", defaultMessage: "Manage channels" });
}

/** Per source, at most this many items start drafting an hour (`drafts.MAX_DRAFTS_PER_HOUR`). */
export const MAX_DRAFTS_PER_HOUR = 3;

const errors = defineMessages({
  invalid_url: { id: "feeds.error.invalid_url", defaultMessage: "Enter a feed address that starts with http:// or https://." },
  private_address: {
    id: "feeds.error.private_address",
    defaultMessage: "That address points to a private or local network. Use a public feed address.",
  },
  unsafe_url: { id: "feeds.error.address_not_opened", defaultMessage: "Couldn't open that address. Check the address and try again." },
  timeout: { id: "feeds.error.timeout", defaultMessage: "The feed took too long to answer." },
  connect: { id: "feeds.error.connect", defaultMessage: "Couldn't connect to the feed's site." },
  too_large: { id: "feeds.error.too_large", defaultMessage: "The feed is larger than 2 MB." },
  http_status: { id: "feeds.error.http_status", defaultMessage: "The site answered with an error." },
  not_a_feed: {
    id: "feeds.error.not_a_feed",
    defaultMessage: "That page isn't an RSS or Atom feed. Look for a link named RSS or Feed on the site.",
  },
  conflict: { id: "feeds.error.conflict", defaultMessage: "You already follow this feed." },
  limit: { id: "feeds.error.limit", defaultMessage: "You follow the most feeds allowed. Remove one to add another." },
  invalid_argument: { id: "feeds.error.invalid_argument", defaultMessage: "Choose at least one connected channel." },
  not_found: { id: "feeds.error.not_found", defaultMessage: "This feed no longer exists." },
});

export const FEED_MODES: FeedMode[] = ["draft", "queue", "auto_publish"];

export function modeLabel(intl: IntlShape, mode: FeedMode): string {
  return intl.formatMessage(modes[mode]);
}

export function modeHint(intl: IntlShape, mode: FeedMode): string {
  return intl.formatMessage(modeHints[mode]);
}

export function statusLabel(intl: IntlShape, status: FeedStatus): string {
  if (status === "paused_plan") return cloudLines.feedPausedPlan?.(intl.formatMessage) ?? intl.formatMessage(statuses.off);
  return intl.formatMessage(statuses[status]);
}

export function entryStatusLabel(intl: IntlShape, status: FeedEntryStatus): string {
  return intl.formatMessage(entryStatuses[status]);
}

export function entryErrorLabel(intl: IntlShape, code: string | null): string | null {
  if (!code) return null;
  if (code === "account_suspended") return cloudLines.feedEntryAccountSuspended?.(intl.formatMessage) ?? null;
  const message = entryErrors[code as keyof typeof entryErrors];
  return message ? intl.formatMessage(message) : null;
}

const shortTime = (intl: IntlShape, at: string | null) => (at ? intl.formatTime(at, { timeStyle: "short" }) : "—");

/** Why a waiting item waits, or null when it starts now (or the code is unknown). */
export function waitReasonLabel(intl: IntlShape, reason: FeedWaitReason | null, until: string | null): string | null {
  switch (reason) {
    case "off":
      return intl.formatMessage({ id: "feeds.wait.off", defaultMessage: "Waits until you turn the feed on" });
    case "failing":
      return intl.formatMessage({ id: "feeds.wait.failing", defaultMessage: "Waits until you turn the feed back on" });
    case "plan":
      return cloudLines.feedWaitPlan?.(intl.formatMessage) ?? null;
    case "credits":
      return intl.formatMessage({ id: "feeds.wait.credits", defaultMessage: "Waits for credits: drafted after you buy them" });
    case "capped":
      return intl.formatMessage(
        { id: "feeds.wait.capped", defaultMessage: "Hourly limit of {max} drafts per feed: the next starts at {time}" },
        { max: MAX_DRAFTS_PER_HOUR, time: shortTime(intl, until) }
      );
    case "in_line":
      return intl.formatMessage({ id: "feeds.wait.in_line", defaultMessage: "In line: another item is being written" });
    default:
      return null;
  }
}

/** The waiting items are being written now (or next in line), so the card is worth re-reading. */
export function isDrafting(feed: Feed): boolean {
  return feed.waiting_count > 0 && (feed.wait_reason === null || feed.wait_reason === "in_line");
}

/** Check now's words while drafts wait on something the user (or the clock) changes. */
function checkWaitText(intl: IntlShape, poll: FeedPoll, feed: Feed): string | null {
  const fresh = poll.new_entries;
  const waiting = feed.waiting_count;
  switch (feed.wait_reason) {
    case "off":
      return intl.formatMessage(
        {
          id: "feeds.check_wait.off",
          defaultMessage:
            "{fresh, plural, =0 {No new items.} one {Saved # new item.} other {Saved # new items.}} {waiting, plural, one {# draft waits} other {# drafts wait}} until you turn the feed on.",
        },
        { fresh, waiting }
      );
    case "failing":
      return intl.formatMessage(
        {
          id: "feeds.check_wait.failing",
          defaultMessage:
            "{fresh, plural, =0 {No new items.} one {Saved # new item.} other {Saved # new items.}} {waiting, plural, one {# draft waits} other {# drafts wait}} until you turn the feed back on.",
        },
        { fresh, waiting }
      );
    case "plan":
      return cloudLines.feedCheckWaitPlan?.(intl.formatMessage, fresh, waiting) ?? null;
    case "credits":
      return intl.formatMessage(
        {
          id: "feeds.check_wait.credits",
          defaultMessage:
            "{fresh, plural, =0 {No new items.} one {Saved # new item.} other {Saved # new items.}} {waiting, plural, one {# draft waits} other {# drafts wait}} until you add credits.",
        },
        { fresh, waiting }
      );
    case "capped":
      return intl.formatMessage(
        {
          id: "feeds.check_wait.capped",
          defaultMessage:
            "{fresh, plural, =0 {No new items.} one {Saved # new item.} other {Saved # new items.}} {waiting, plural, one {# draft waits} other {# drafts wait}} for the hourly limit: the next starts at {time}.",
        },
        { fresh, waiting, time: shortTime(intl, feed.wait_until) }
      );
    default:
      return null;
  }
}

/**
 * What Check now did, from the poll and the feed's state after it: a failed
 * read; new items saved while drafts wait (off, paused, out of credits, the
 * hourly cap) and until when; drafts being written (new items and ones that
 * waited); or nothing new and nothing waiting.
 */
export function checkToast(intl: IntlShape, poll: FeedPoll, feed: Feed): { kind: "success" | "info" | "error"; text: string } {
  if (poll.status === "failed") {
    return {
      kind: "error",
      text: intl.formatMessage(
        { id: "feeds.check_failed", defaultMessage: "Could not read the feed: {reason}" },
        { reason: errorCodeLabel(intl, poll.error) ?? "—" }
      ),
    };
  }
  if (feed.waiting_count === 0) {
    return { kind: "success", text: intl.formatMessage({ id: "feeds.check_none", defaultMessage: "No new items." }) };
  }
  const waits = checkWaitText(intl, poll, feed);
  if (waits) return { kind: "info", text: waits };
  return {
    kind: "success",
    text: intl.formatMessage(
      {
        id: "feeds.check_drafting",
        defaultMessage:
          "{fresh, plural, =0 {No new items.} one {# new item.} other {# new items.}} Writing {waiting, plural, one {# draft} other {# drafts}}…",
      },
      { fresh: poll.new_entries, waiting: feed.waiting_count }
    ),
  };
}

/** A poll or fetch error code's words (a feed's `last_error`), or null. */
export function errorCodeLabel(intl: IntlShape, code: string | null): string | null {
  if (!code) return null;
  const message = errors[code as keyof typeof errors];
  return message ? intl.formatMessage(message) : null;
}

/** A refusal's words by its code; `fallback` for anything else. */
export function refusalText(intl: IntlShape, error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  return errorCodeLabel(intl, error.code) ?? fallback;
}
