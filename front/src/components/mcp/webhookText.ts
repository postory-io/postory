import { defineMessages, type IntlShape } from "react-intl";

import { ApiError } from "@/services/api";

/**
 * The words the Webhooks tab shows for the server's fixed vocabulary: event
 * names, refusal codes (`ApiError.code`, never the server's English )
 * and a delivery's error codes.
 */
const events = defineMessages({
  "post.published": { id: "mcp.webhooks.event.post_published", defaultMessage: "A post was published" },
  "post.failed": { id: "mcp.webhooks.event.post_failed", defaultMessage: "A post failed to publish" },
  "post.scheduled": { id: "mcp.webhooks.event.post_scheduled", defaultMessage: "A post was scheduled" },
  "reply.received": { id: "mcp.webhooks.event.reply_received", defaultMessage: "Someone replied to a post" },
  "import.completed": { id: "mcp.webhooks.event.import_completed", defaultMessage: "A data refresh finished" },
  "webhook.test": { id: "mcp.webhooks.event.webhook_test", defaultMessage: "Test event" },
});

const refusals = defineMessages({
  private_address: {
    id: "mcp.webhooks.error.private_address",
    defaultMessage: "That URL points to a private or local address. Use a public https:// address.",
  },
  invalid_argument: {
    id: "mcp.webhooks.error.invalid_argument",
    defaultMessage: "Check the URL (https:// only) and choose at least one event.",
  },
  limit: { id: "mcp.webhooks.error.limit", defaultMessage: "You have the most webhooks allowed. Delete one first." },
  off: { id: "mcp.webhooks.error.off", defaultMessage: "This webhook is turned off. Turn it on to send a test." },
  not_found: { id: "mcp.webhooks.error.not_found", defaultMessage: "This webhook no longer exists." },
});

/** An `invalid_argument` refusal's words by its `reason` (`webhooks/endpoints._url`, `_events`). */
const invalidReasons = defineMessages({
  host_unresolved: {
    id: "mcp.webhooks.error.host_unresolved",
    defaultMessage: "We couldn’t find that address. Check the host name in the URL.",
  },
  bad_url: { id: "mcp.webhooks.error.bad_url", defaultMessage: "Use an https:// address with no user name or password." },
  too_long: { id: "mcp.webhooks.error.too_long", defaultMessage: "The URL is too long (2,000 characters at most)." },
  no_events: { id: "mcp.webhooks.error.no_events", defaultMessage: "Choose at least one event." },
  unknown_event: { id: "mcp.webhooks.error.unknown_event", defaultMessage: "Choose events from the list." },
});

const deliveryErrors = defineMessages({
  timeout: { id: "mcp.webhooks.delivery_error.timeout", defaultMessage: "No answer within 5 seconds" },
  connect: { id: "mcp.webhooks.delivery_error.connect", defaultMessage: "Could not connect" },
  private_address: { id: "mcp.webhooks.delivery_error.private_address", defaultMessage: "Private address refused" },
  unsafe_url: { id: "mcp.webhooks.delivery_error.unsafe_url", defaultMessage: "URL refused" },
  http_error: { id: "mcp.webhooks.delivery_error.http_error", defaultMessage: "Connection error" },
  error: { id: "mcp.webhooks.delivery_error.error", defaultMessage: "Could not send" },
});

export function eventLabel(intl: IntlShape, type: string): string {
  const message = events[type as keyof typeof events];
  return message ? intl.formatMessage(message) : type;
}

export function deliveryErrorLabel(intl: IntlShape, code: string): string {
  const message = deliveryErrors[code as keyof typeof deliveryErrors];
  return message ? intl.formatMessage(message) : code;
}

/** A refusal's words by its code (an `invalid_argument` by its `reason` when
 * it names a known one); `fallback` for anything else. */
export function refusalText(intl: IntlShape, error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  const fields = error.detailData ?? {};
  // The web meets two conflicts: the cap (it names `limit`) and a test send
  // to a webhook that is off (re-enabling one is never refused here).
  if (error.code === "conflict") return intl.formatMessage(fields.limit !== undefined ? refusals.limit : refusals.off);
  if (error.code === "invalid_argument" && typeof fields.reason === "string") {
    const reason = invalidReasons[fields.reason as keyof typeof invalidReasons];
    if (reason) return intl.formatMessage(reason);
  }
  const message = refusals[error.code as keyof typeof refusals];
  return message ? intl.formatMessage(message) : fallback;
}
