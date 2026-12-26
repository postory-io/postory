import type { IntlShape } from "react-intl";
import type { NextPart } from "@/types/scheduled-post";

/** Of several accounts' threads waiting between parts, the one whose next part goes first. */
export function soonestPart(parts: readonly (NextPart | null | undefined)[]): NextPart | undefined {
  return parts
    .filter((part): part is NextPart => !!part)
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at))[0];
}

/** How far a thread waiting between parts got: "1 of 2 published". */
export function partsOutLabel(part: NextPart, intl: IntlShape): string {
  return intl.formatMessage(
    { id: "post_status.parts_published", defaultMessage: "{published} of {parts} published" },
    { published: part.published, parts: part.parts },
  );
}

/** When its next part goes: "next in 5 min" under an hour, the time past it, "sending the next part" once due.
 *  `comment`: the post is out and what waits is a comment added to it. */
export function nextPartLabel(at: string, now: Date, intl: IntlShape, comment = false): string {
  const due = new Date(at);
  const left = due.getTime() - now.getTime();
  if (left <= 0 && comment) return intl.formatMessage({ id: "post_status.comment_now", defaultMessage: "sending the comment" });
  if (left <= 0) return intl.formatMessage({ id: "post_status.next_part_now", defaultMessage: "sending the next part" });
  const minutes = Math.ceil(left / 60_000);
  if (minutes < 60 && comment) {
    return intl.formatMessage({ id: "post_status.comment_in", defaultMessage: "comment in {minutes} min" }, { minutes });
  }
  if (minutes < 60) {
    return intl.formatMessage({ id: "post_status.next_part_in", defaultMessage: "next part in {minutes} min" }, { minutes });
  }
  const time = due.toDateString() === now.toDateString()
    ? intl.formatTime(due, { hour: "numeric", minute: "2-digit" })
    : intl.formatDate(due, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  if (comment) return intl.formatMessage({ id: "post_status.comment_at", defaultMessage: "comment at {time}" }, { time });
  return intl.formatMessage({ id: "post_status.next_part_at", defaultMessage: "next part at {time}" }, { time });
}
