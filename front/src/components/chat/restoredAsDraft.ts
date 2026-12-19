import type { IntlShape } from "react-intl";

import type { SessionDetail, SessionPost } from "@/types/session";

const QUEUED = new Set(["queued", "scheduled"]);

/** A card the Remove post also unschedules: its publish is queued. */
export function isQueued(post: SessionPost | undefined): boolean {
  return QUEUED.has(post?.placement?.state ?? "");
}

/** How many accounts each part of a restore holds: re-armed, time passed, refused. */
export interface RestoreParts {
  rearmed: number;
  passed: number;
  refused: number;
}

/**
 * Every part of what a restore did to the publishes its Remove cancelled: re-armed,
 * passed and refused at once — a mixed restore (X back, Threads' time gone) is told whole, since the
 * restore deletes the rows it could not re-arm. Null when all came back or it had no publish. Read from the
 * restore's own outcome (`after.restore`), never the card's old time.
 */
export function restoreParts(after: SessionDetail): RestoreParts | null {
  const outcome = after.restore;
  if (!outcome || (!outcome.passed.length && !outcome.refused.length)) return null;
  return { rearmed: outcome.rearmed.length, passed: outcome.passed.length, refused: outcome.refused.length };
}

/** The restore's notice: each part that applies, then the chat's "schedule it for …" offer; null when none. */
export function restoreNotice(after: SessionDetail, formatMessage: IntlShape["formatMessage"]): string | null {
  const parts = restoreParts(after);
  if (!parts) return null;
  return [
    parts.rearmed
      ? formatMessage({ id: "post_studio.restore.rearmed_part", defaultMessage: "Scheduled again on {count, plural, one {# account} other {# accounts}}." }, { count: parts.rearmed })
      : formatMessage({ id: "post_studio.restore.draft_lead", defaultMessage: "It's back as a draft." }),
    parts.passed
      ? formatMessage({ id: "post_studio.restore.passed_part", defaultMessage: "Its time has passed on {count, plural, one {# account} other {# accounts}}." }, { count: parts.passed })
      : null,
    parts.refused
      ? formatMessage({ id: "post_studio.restore.refused_part", defaultMessage: "It couldn't be scheduled again on {count, plural, one {# account} other {# accounts}}." }, { count: parts.refused })
      : null,
    formatMessage({ id: "post_studio.restore.retry_hint", defaultMessage: "Say \"schedule it for …\" to retry." }),
  ].filter(Boolean).join(" ");
}
