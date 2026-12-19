import type { IntlShape, MessageDescriptor } from "react-intl";

import type { AccountDataStream } from "@/types/accountData";

/**
 * How the streams are NAMED and COUNTED in a finished run's toast
 * (`dataRunFinishMessage`). Not `short.toLowerCase()`: "posts and replies" is
 * its own catalogue noun, since uk has no such casing rule.
 */
const STREAM_NAME: Record<AccountDataStream, MessageDescriptor> = {
  posts: { id: "connectors.data.stream_noun.posts", defaultMessage: "posts" },
  replies: { id: "connectors.data.stream_noun.replies", defaultMessage: "replies" },
  received_replies: { id: "connectors.data.stream_noun.received_replies", defaultMessage: "comments" },
};

/** The stream's noun inside a list — "posts", "replies to your posts". */
export function streamLabel(intl: IntlShape, stream: AccountDataStream): string {
  return intl.formatMessage(STREAM_NAME[stream]);
}

/**
 * `12 posts` · `1 reply` — a count of one stream's ROWS, the number in the app
 * locale and the noun agreeing with it (uk has four plural forms).
 */
export function streamRows(intl: IntlShape, stream: AccountDataStream, n: number): string {
  const values = { count: intl.formatNumber(n), n };
  switch (stream) {
    case "posts":
      return intl.formatMessage({ id: "connectors.data.count.posts", defaultMessage: "{count} {n, plural, one {post} other {posts}}" }, values);
    case "replies":
      return intl.formatMessage({ id: "connectors.data.count.replies", defaultMessage: "{count} {n, plural, one {reply} other {replies}}" }, values);
    case "received_replies":
      return intl.formatMessage({ id: "connectors.data.count.received_replies", defaultMessage: "{count} {n, plural, one {comment} other {comments}}" }, values);
  }
}

/** `a, b and c` · `a, b or c` — no Oxford comma, the joiner from the catalogue. */
export function joinList(intl: IntlShape, words: string[], joiner: "and" | "or"): string {
  if (words.length <= 1) return words[0] ?? "";
  const head = words.slice(0, -1).join(", ");
  const last = words[words.length - 1];
  return joiner === "and"
    ? intl.formatMessage({ id: "connectors.data_drawer.list_and", defaultMessage: "{head} and {last}" }, { head, last })
    : intl.formatMessage({ id: "connectors.data_drawer.list_or", defaultMessage: "{head} or {last}" }, { head, last });
}
