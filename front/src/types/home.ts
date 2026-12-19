/**
 * The start page's attention strip — the camelCase mirror of
 * `back/app/schemas/home.py` (`GET /api/home/attention`).
 *
 * Hand-mirrored: the generated `api.generated.ts` carries the snake_case wire
 * shape, and the crossStack parity test pins the attention keys against the
 * backend source.
 */

export type AttentionKey =
  | "failed_posts"
  | "failed_replies"
  | "overdue_reminders"
  | "reconnect"
  | "suspended_accounts"
  | "stale_style"
  | "unanswered_comments";

export interface HomeAttention {
  key: AttentionKey;
  count: number;
}

/** One connected account as the strip reads it. */
export interface HomeAttentionAccount {
  connectionId: string;
  platform: string;
  handle: string | null;
  /** Drives the avatar initials fallback (and its colour), as on the accounts page. */
  displayName: string | null;
  avatarUrl: string | null;
  needsReconnect: boolean;
  /** Why, when `needsReconnect`: `reauth` (legacy X sign-in) or the dead token status. */
  reconnectReason: "reauth" | "expired" | "revoked" | "refresh_failed" | null;
  suspended: boolean;
  /** processing | completed | error */
  processingStatus: string | null;
  /** Instagram only: `instagram_login` | `facebook_login`; Reconnect opens that tile. */
  authVariant?: string | null;
}

export interface HomeFailedReplies {
  connectionId: string;
  handle: string | null;
  /** x | threads | bluesky — whose received replies these are. */
  platform: string;
  count: number;
}

/** An account whose style profile was last built 30+ days ago (switch on). */
export interface HomeStaleStyle {
  connectionId: string;
  handle: string | null;
  /** x | threads | bluesky */
  platform: string;
  refreshedAt: string;
}

/** A channel's comments with no reply yet (last 7 days, from its cached data). */
export interface HomeUnansweredComments {
  connectionId: string;
  count: number;
}

/** `GET /api/home/attention`. */
export interface HomeAttentionRead {
  accounts: HomeAttentionAccount[];
  /** The account the keys were scoped to; null = all accounts. */
  scopeConnectionId: string | null;
  attention: HomeAttention[];
  failedReplies: HomeFailedReplies[];
  staleStyles: HomeStaleStyle[];
  unansweredComments: HomeUnansweredComments[];
}
