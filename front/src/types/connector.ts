import type { ConnectorDataSummary } from "@/types/accountData";
import type { ConnectionTextLimits } from "@/lib/networkLimits";
import type { McpClientKind } from "@/types/mcpClient";

export type CapabilityState = "available" | "needs_reconnect" | "not_available_yet" | "unsupported";

export interface ConnectorResponse {
  id: string;
  platform: string;
  platform_user_id: string | null;
  platform_username: string | null;
  platform_display_name?: string | null;
  platform_avatar_url: string | null;
  /** An account connected on Postory Cloud and shown in this copy: the cloud's page where it is managed. */
  manage_url?: string | null;
  verified_type?: string | null;
  /** The account's followers (a YouTube channel's subscribers); null until a refresh read it. */
  followers_count?: number | null;
  /** X only: the subscription X reports to the account's own token — Basic,
   *  Premium, PremiumPlus, or "None" when free; null until read. */
  subscription_type?: string | null;
  bio: string | null;
  processing_status: "processing" | "completed" | "error" | null;
  processing_error: string | null;
  /** Stable code(s) for `processing_error`, comma-joined; render through
   *  `processingIssueText`, never the text. */
  processing_error_code?: string | null;
  processing_stage:
    | "fetching_posts"
    | "analyzing_style"
    | "building_voice"
    | "fetching_replies"
    | null;
  posts_fetched_count: number | null;
  replies_fetched_count?: number | null;
  new_posts_trained: number | null;
  connected_at: string;
  // Row heartbeat: a live background analysis bumps this at least every minute,
  // so the welcome stall watchdog can tell a slow-but-alive run from a dead one.
  updated_at?: string | null;
  token_status?: "valid" | "expired" | "refresh_failed" | "revoked";
  // True when this X connection is still on OAuth 1.0a and must be reconnected via
  // OAuth 2.0 before any action (post, audit, refresh). Always false for non-X.
  requires_reauth?: boolean;
  // Threads reply-scope status. false = missing (reconnect to enable replies /
  // thread posts); true = granted; null/undefined = unknown or non-Threads.
  reply_permission?: boolean | null;
  is_plan_paused?: boolean;
  // Suspended by the plan cap (over max_social_accounts). Visible on the accounts
  // page with a badge, but unusable (hidden from pickers, can't refresh/reconnect/
  // publish) until the user upgrades or disconnects another account.
  suspended?: boolean;
  // X account-data rollup, filled by GET /api/accounts from ONE aggregate query
  // over the user's connections (the accounts page polls that list every second
  // while a connection is processing, so a query per card is not acceptable).
  // Absent/null on platforms that have no archive.
  data_summary?: ConnectorDataSummary | null;
  // The network registry's view of this account: `limit` to write
  // for, `publish_limit` refused past, `tier` premium / free / unknown on X.
  // Null on a platform without a provider.
  text_limits?: ConnectionTextLimits | null;
  /** What the open post's Mastodon content warning takes off `text_limits` (`withContentWarnings`). */
  contentWarningChars?: number;
  media_item_limit?: number | null;
  capability_states?: Record<string, CapabilityState> | null;
  /** Instagram only: the way the row was connected, so Reconnect opens the
   *  same tile (`connectKeyFor`); null on every other network. */
  auth_variant?: "instagram_login" | "facebook_login" | null;
  /** Telegram only: why the bot can no longer post in the chat — removed,
   *  still there without the right to post, or the person who connected the
   *  chat is no longer its admin; null while it can. */
  lost_reason?: "bot_removed" | "bot_cannot_post" | "connector_not_admin" | null;
  /** The account's posting slots are on; false: no Queue for a
   *  post that targets it (`lib/postingSlots`). Absent reads as on. */
  slots_enabled?: boolean;
}

export interface ConnectorsListResponse {
  connectors: ConnectorResponse[];
}

export interface ThreadsAuthUrlResponse {
  auth_url: string;
}

export interface ThreadsPost {
  id: string;
  text?: string;
  timestamp?: string;
  permalink?: string;
  media_type?: string;
  // Threads: single media_url. X: media_urls list. Both may be present.
  media_url?: string;
  media_urls?: string[];
  // X video: `media_urls[0]` is the THUMBNAIL the parser stored, the playable
  // mp4 is here. `<video src>` must prefer this and use the thumbnail as the
  // poster — feeding the thumbnail to `src` is why X videos never played.
  video_urls?: string[];
  views: number;
  likes: number;
  replies: number;
  reposts: number;
  quotes: number;
  shares?: number;
  // The archive says what a platform cannot count instead of sending zeros
  // (`x_data/platform_metrics.py`): `metrics_available: false` is a Threads
  // post before 2024-04-13 (no counts at all), `views_available: false` is
  // Bluesky (no view counts). Absent means the counts are real.
  metrics_available?: boolean;
  views_available?: boolean;
  // Postory's own record of a post it just published: its zeros were never
  // read from the network (`x_data/content.py`). Present only when true.
  provisional?: boolean;
  // X reply-only fields (populated by fetch_x_replies).
  is_reply?: boolean;
  is_repost?: boolean;
  is_quote_post?: boolean;
  in_reply_to_id?: string | null;
  parent?: ThreadsPost | null;
  // X-only: author info (the user themselves for own posts; the replied-to
  // author when populated on a `parent` dict).
  author_username?: string | null;
  author_display_name?: string | null;
  author_avatar_url?: string | null;
  // X thread structure: `is_nested` — this item is a reply inside a thread
  // rather than a top-level post; `is_self_thread` — it continues the author's
  // own thread. Used only to label the row, never to filter it.
  is_nested?: boolean;
  is_self_thread?: boolean;
  /**
   * Write provenance, joined onto the archive row at read time from the two
   * delivery tables (`back/app/services/x_data/provenance.py`). Present ONLY
   * when the post was sent through a connected AI app over MCP, so absent is
   * the normal case and every other writer adds no key at all. Same pair the
   * drafts list carries, so `ViaAiAppChip` is one contract.
   */
  created_via?: string | null;
  /** Who sent it (`ViaAiAppChip`): an AI app or an API key. */
  mcp_client_kind?: McpClientKind | null;
  /** The app's or key's own name, or null when its grant/registration is gone. */
  mcp_client_label?: string | null;
}

export interface ThreadsProfileInsights {
  followers_count: number;
  views: number;
  likes: number;
  replies: number;
  reposts: number;
  quotes: number;
  // Threads exposes `shares` only per-post; this is the 30d sum from per-post
  // insights, not from the user-level threads_insights endpoint.
  shares: number;
}

export interface XAuthUrlResponse {
  auth_url: string;
  state: string;
}

export interface XPublishResponse {
  tweet_id: string | null;
  permalink: string | null;
}

export interface LinkedInAuthUrlResponse {
  auth_url: string;
  state: string;
}

/** Bluesky counts no views and no shares: likes, replies, reposts, quotes. */
export interface BlueskyProfileInsights {
  followers_count: number;
  following_count: number;
  posts_count: number;
  views: number;
  likes: number;
  replies: number;
  reposts: number;
  quotes: number;
}

/** Instagram, Facebook Pages: the profile counts the channel refresh read;
 *  null for one the network does not give (a Page's following and posts). */
export interface ChannelProfileInsights {
  followers_count: number | null;
  total_likes?: number | null;
  /** TikTok's ``profile_deep_link`` (user.info.profile). */
  profile_url?: string | null;
  /** TikTok's ``profile_web_link`` (user.info.profile): the profile's web page. */
  profile_web_url?: string | null;
  following_count: number | null;
  posts_count: number | null;
}

export interface XProfileInsights {
  followers_count: number;
  following_count: number;
  tweet_count: number;
  views: number;
  likes: number;
  replies: number;
  reposts: number;
  quotes: number;
}

export interface AccountSettingsResponse {
  bio: string | null;
  enriched_bio: string | null;
  bio_override: string | null;
  bio_auto_enabled: boolean;
  writer_instructions: string | null;
  voice_matching_enabled: boolean;
  /** The voice: the built style profile and its text. */
  voice_profile?: Record<string, unknown> | null;
  voice_profile_text: string;
  /** The user's edit, read instead of the built text while `voice_profile_auto` is off. */
  voice_profile_override: string | null;
  voice_profile_auto: boolean;
  voice_refreshed_at: string | null;
  /** Archive posts and replies with text; `voice_ready` = the user's own profile, or posts >= `voice_min_posts`. */
  voice_post_count: number;
  voice_reply_count: number;
  voice_ready: boolean;
  voice_min_posts: number;
  /** Postory reads this network's posts and can build the profile; false (LinkedIn): the user writes it. */
  voice_buildable?: boolean;
  /** A paid "Refresh writing profile" run is in flight, and what one costs. */
  voice_refresh_active: boolean;
  voice_refresh_price: number;
  /** A data refresh holds the account: "Refresh writing profile" is refused 409 until it ends. */
  data_refresh_active?: boolean;
  /**
   * The language new posts are written in: read from the posts ("" = no clear
   * majority, null = not read yet) or set by the user (`posting_language_source` "user").
   * `posting_language_reading`: this request started a read; read the settings again for it.
   */
  posting_language?: string | null;
  posting_language_source?: string | null;
  posting_language_at?: string | null;
  posting_language_reading?: boolean;
}

export interface AccountSettingsUpdate {
  bio_override?: string | null;
  bio_auto_enabled?: boolean;
  writer_instructions?: string | null;
  voice_matching_enabled?: boolean;
  voice_profile_override?: string | null;
  voice_profile_auto?: boolean;
  /** The user's language for new posts; null puts the account back on the one read from its posts. */
  posting_language?: string | null;
}

/** `POST /api/accounts/{id}/voice/refresh` — the paid "Refresh writing profile" run. */
export interface VoiceRefreshResponse {
  run_id: string;
  status: string;
}

export interface ConnectorDetailResponse {
  id: string;
  platform: string;
  platform_user_id: string | null;
  platform_username: string | null;
  platform_display_name?: string | null;
  platform_avatar_url: string | null;
  verified_type?: string | null;
  bio: string | null;
  last_posts: ThreadsPost[] | null;
  last_replies?: ThreadsPost[] | null;
  processing_status: "processing" | "completed" | "error" | null;
  processing_error: string | null;
  /** Stable code(s) for `processing_error`, comma-joined; render through
   *  `processingIssueText`, never the text. */
  processing_error_code?: string | null;
  connected_at: string;
  profile_insights:
    | ThreadsProfileInsights
    | XProfileInsights
    | BlueskyProfileInsights
    | ChannelProfileInsights
    | null;
  token_status?: "valid" | "expired" | "refresh_failed" | "revoked";
  // True when this X connection is still on OAuth 1.0a and must be reconnected via
  // OAuth 2.0 before any action. Always false for non-X.
  requires_reauth?: boolean;
  // Threads reply-scope status. false = missing (reconnect to enable replies /
  // thread posts); true = granted; null/undefined = unknown or non-Threads.
  reply_permission?: boolean | null;
}
