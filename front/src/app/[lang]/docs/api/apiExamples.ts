/**
 * Every hand-written example on /docs/api — code, not copy — in one place, so
 * a wrong curl or a stale body is a one-line fix here. The rest of each
 * reference page (parameters, body fields, the minimal body of every other
 * operation, the response shape) is generated from the contract in
 * `apiDocs.ts`.
 */
import { SITE_URL } from "@/edition/site";
import { PROBLEM_TYPE_BASE } from "@/content/api/editionDocs";

export const API_ORIGIN = SITE_URL;
export const API_BASE_URL = `${API_ORIGIN}/api/v1`;

/** The key, as every example sends it. */
export const KEY_ENV = "$POSTORY_API_KEY";

/** A placeholder an example user replaces: `<connection_id>`. */
export const placeholder = (name: string) => `<${name}>`;

/**
 * Request bodies for the operations a reader starts with, keyed
 * `"<METHOD> <path>"`. Each names its accounts (`connection_ids`, from
 * GET /api/v1/accounts): a user with several and no default gets 409
 * account_choice_required without them. The reference renders these as the
 * curl example; the quickstart's "first draft" is the POST /api/v1/posts one.
 */
export const BODY_EXAMPLES: Record<string, Record<string, unknown>> = {
  "POST /api/v1/generations": {
    request: "Write a post about our new release: https://example.com/release",
    connection_ids: [placeholder("connection_id from accounts")],
    idempotency_key: placeholder("a new UUID per request"),
  },
  "POST /api/v1/posts": {
    parts: [{ text: "Hello from the Postory API" }],
    mode: "draft",
    connection_ids: [placeholder("connection_id from accounts")],
  },
  "POST /api/v1/drafts": {
    parts: [{ text: "First post of the thread" }, { text: "Second post" }],
    connection_ids: [placeholder("connection_id")],
  },
  "POST /api/v1/labels": { name: "Launch", color: "spot" },
  "POST /api/v1/elements": {
    name: "Our product",
    slug: "our-product",
    text: "Acme, a scheduling app for small teams",
    asset_ids: [placeholder("image id from media library")],
  },
  "POST /api/v1/drafts/{post_id}/publish": {
    confirmation_token: placeholder("confirmation_token from preflight"),
  },
  "POST /api/v1/drafts/{post_id}/schedule": {
    scheduled_at: placeholder("ISO time 2 min–30 days ahead"),
  },
  "POST /api/v1/media": {
    post_id: placeholder("post_id"),
    file_name: "photo.jpg",
    mime_type: "image/jpeg",
    file_size: 184320,
  },
  "PATCH /api/v1/tool-connectors/{connection_id}": { enabled: false },
  "POST /api/v1/webhooks": {
    url: "https://example.com/postory-webhook",
    events: ["post.published", "post.failed"],
  },
  "POST /api/v1/videos/quote": {
    prompt: "Steam rises from a coffee cup on a sunny desk, slow push-in",
    model: "x-ai/grok-imagine-video-1.5-lite",
    aspect_ratio: "16:9",
    duration: 5,
    resolution: "480p",
  },
  "POST /api/v1/videos": {
    confirmation_token: placeholder("confirmation_token from POST /videos/quote"),
  },
  "POST /api/v1/voices/quote": {
    description: "Woman, about 25. Warm and bright, a light American accent, an easy pace, as if she talks to a friend.",
    text: "Okay, honestly, I did not believe in these serums at all. But after three weeks my skin really looks more even. Let me show you.",
    language: "en",
  },
  "POST /api/v1/voices": {
    confirmation_token: placeholder("confirmation_token from POST /voices/quote"),
  },
  // true puts the post back to a draft; false leaves it scheduled with no delivery.
  "POST /api/v1/deliveries/{scheduled_post_id}/cancel": { return_to_draft: true },
};

const POST_URL = `${API_ORIGIN}/calendar?view=list&focus=<post_id>`;
const X_ACCOUNT = { connection_id: "<connection_id>", platform: "x", handle: "yourhandle" };
const ACTING_AS = { postory: "you@example.com", x: "yourhandle", label: "@yourhandle · X", plan: "free" };
const DRAFT = {
  id: "<post_id>",
  status: "draft",
  created_via: "api",
  connection_id: "<connection_id>",
  handle: "yourhandle",
  parts: [{ n: 1, id: null, media_ids: [], chars: 26, limit: 25000, fits: true, advice: 280, over_advice: false }],
  share_with_followers: true,
  event_date: "2026-12-01T09:00:00+00:00",
  created_at: "2026-12-01T09:00:00+00:00",
  updated_at: "2026-12-01T09:00:00+00:00",
  delivered_to: [],
  schedules: [],
  validation: { ok: true, issues: [], warnings: [] },
  platform: "x",
  url: POST_URL,
};
const IMPORTED_AT = "2026-11-19T14:00:00+00:00";
const METRICS_AT = "2026-11-19T14:00:00+00:00";
const TOP_POST = {
  id: "1862000000000000002",
  url: "https://x.com/yourhandle/status/1862000000000000002",
  text: "Small teams win on speed, not budget.",
  posted_at: "2026-11-11T17:15:00+00:00",
  views: 4120,
  engagement: 98,
  media_type: "TEXT",
  metrics_as_of: METRICS_AT,
};
const SAVED_POST = {
  id: "1862000000000000001",
  text: "Shipped dark mode today. Took three tries to get the contrast right.",
  timestamp: "2026-11-17T17:15:00+00:00",
  permalink: "https://x.com/yourhandle/status/1862000000000000001",
  views: 1830,
  likes: 42,
  replies: 3,
  reposts: 6,
  quotes: 0,
  metrics_as_of: METRICS_AT,
};
const SAVED_REPLY = {
  id: "1863000000000000001",
  text: "We use a weekly batch on Mondays, it works.",
  timestamp: "2026-11-16T17:15:00+00:00",
  permalink: "https://x.com/yourhandle/status/1863000000000000001",
  views: 0,
  likes: 4,
  replies: 0,
  reposts: 0,
  quotes: 0,
};
const REPLY_PARENT = {
  id: "1861000000000000001",
  text: "How do you plan your posts each week?",
  timestamp: "2026-11-15T17:15:00+00:00",
  author_username: "someone",
  author_display_name: "Someone",
};
/** A read's `freshness` block three hours after the account's last refresh. No refresh walks the user's own
 * replies: theirs dates the newest saved one. */
const freshness = (stream: "posts" | "replies") => ({
  stale: true,
  metrics_refreshed_at: null,
  ...(stream === "replies" && { newest_saved_reply_at: "2026-11-18T17:15:00+00:00" }),
  [stream]: { last_refresh_at: IMPORTED_AT, age_hours: 3, age_minutes: 180 },
  hint:
    stream === "posts"
      ? "Posts were last refreshed 3 hours ago. A read refreshes data older than an hour; none ran for this one, so this is the archive as it was. Tell the user when the data was last refreshed."
      : "Newest saved reply: 2026-11-18 UTC. Replies the user wrote outside Postory since then, and some before, may be missing, so an empty or short answer does not mean there were none. A refresh does not fetch the user's own replies, so this read starts none and costs nothing.",
});
const MEDIA = {
  id: "<media_id>",
  part: 1,
  type: "image",
  mime_type: "image/jpeg",
  size_bytes: 44891,
  file_name: "lake.jpg",
  url: "<media_url>",
};
const draftWithMedia = () => ({
  ...DRAFT,
  parts: [{ ...DRAFT.parts[0], media_ids: ["<media_id>"] }],
});

/**
 * Answers keyed like BODY_EXAMPLES, taken from the real answers of the
 * worktree stack and trimmed; ids, handles and links are placeholders.
 * An operation not here is shaped from the contract, which leaves out a field
 * it does not describe; one the contract cannot shape needs an entry here
 * (apiDocs.test.ts pins that every operation shows an answer).
 */
const LABEL = { id: "<label_id>", name: "Launch", color: "spot" };

const SKILLS_URL = `${API_ORIGIN}/settings/skills`;
const SKILL = {
  id: "<skill_id>",
  slug: "launch-voice",
  name: "Launch voice",
  kind: "general",
  auto_apply: true,
  always: false,
  customized: false,
  description: "Use when the request is a product launch post.",
  instructions: "Lead with the date and what ships. One short sentence per line. No hashtags.",
  cover_asset_id: "<asset_id>",
  cover_url: "https://media.example.com/launch.png",
  cover_kept_from_auto_delete: true,
};

const ELEMENTS_URL = `${API_ORIGIN}/settings/elements`;
const ELEMENT = {
  id: "<item_id>",
  slug: "our-product",
  name: "Our product",
  text: "Acme, a scheduling app for small teams",
  images: [
    {
      asset_id: "<asset_id>",
      url: "https://media.example.com/logo.png",
      width: 1024,
      height: 1024,
      alt_text: "Acme logo",
      available: true,
      kept_from_auto_delete: true,
    },
  ],
};

const TOOL_CONNECTORS_URL = `${API_ORIGIN}/settings/connectors`;
const TOOL_CONNECTION = {
  connection_id: "<connection_id>",
  slug: "notion",
  name: "Notion",
  status: "connected",
  enabled: true,
  auth_kind: "oauth",
  scopes: "default",
  tools: [
    { name: "notion-search", read_only: true, destructive: false, policy: "always", changed: false },
    { name: "notion-create-pages", read_only: false, destructive: false, policy: "ask", changed: false },
    { name: "notion-update-page", read_only: false, destructive: true, policy: "ask", changed: false },
  ],
  review: null,
  last_error_code: null,
  created_at: "2026-12-01T09:00:00+00:00",
};
const ACTING_AS_USER = { postory: "you@example.com", plan: "free" };

/** One post written from a link, as `POST /generations` and `GET /generations/{id}` answer it. */
const GENERATION_ANSWER = {
  generation_id: placeholder("generation_id"),
  status: "succeeded",
  drafts: [
    {
      id: placeholder("post_id"),
      url: POST_URL,
      status: "draft",
      kind: "created",
      at: null,
      accounts: [
        {
          connection_id: placeholder("connection_id"),
          platform: "bluesky",
          handle: "acme.bsky.social",
          label: "@acme.bsky.social · Bluesky",
          own_text: false,
          parts: [{ n: 1, text: "Version 2 is out: search, dark mode and faster sync.", chars: 52, limit: 300, fits: true }],
        },
      ],
      used: { model: "sonnet", language: "English" },
    },
  ],
  message: "Saved one post about the release.",
  skills_used: [],
  warnings: [],
  credits: { text: 0, images: 0, total: 0 },
};

const VIDEO_MODEL = {
  id: "x-ai/grok-imagine-video-1.5-lite",
  label: "Grok Imagine Lite",
  summary: "Real people from their photo, and the cheapest quick clip: up to 15 s.",
  aspects: ["9:16", "1:1", "16:9"],
  durations: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
  resolutions: ["480p", "720p", "1080p"],
  sound: "optional",
  frames: 1,
  price_credits: 0,
};
const VIDEO_START = {
  generation_id: "<generation_id>",
  model: "x-ai/grok-imagine-video-1.5-lite",
  aspect_ratio: "16:9",
  duration: 5,
  resolution: "480p",
  sound: true,
  price_credits: 0,
  destination: { type: "library", folder: null, url: `${API_ORIGIN}/media-library` },
};
const VIDEO_ANSWER = {
  ...VIDEO_START,
  status: "succeeded",
  credits_charged: 0,
  video: {
    url: "https://media.example.com/clip.mp4",
    width: 848,
    height: 480,
    duration_seconds: 5.042,
    file_size: 2884950,
    asset_id: "<asset_id>",
  },
  next: "POST /api/v1/drafts/{post_id}/media/from-library",
  acting_as: ACTING_AS,
};

export const RESPONSE_EXAMPLES: Record<string, unknown> = {
  "POST /api/v1/generations": {
    generation_id: placeholder("generation_id"),
    status: "running",
    next: "GET /api/v1/generations/<generation_id>",
    note: "Postory is still writing; read it with GET /api/v1/generations/<generation_id>. Nothing runs or is charged twice.",
  },
  "GET /api/v1/generations/{generation_id}": GENERATION_ANSWER,
  "POST /api/v1/feeds/preview": {
    preview: {
      url: "https://blog.example.com/feed",
      title: "Example Blog",
      site_url: "https://blog.example.com/",
      entry_count: 12,
      entries: [
        { title: "Launching our new plan", url: "https://blog.example.com/new-plan", published_at: "2026-11-28T09:00:00+00:00" },
        { title: "What we learned this month", url: "https://blog.example.com/month", published_at: "2026-11-21T09:00:00+00:00" },
      ],
    },
  },
  "GET /api/v1/me": {
    user_id: "<user_id>",
    scopes: ["postory:read", "postory:drafts", "postory:publish"],
    key: { name: "n8n workflow", kind: "api_key" },
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "GET /api/v1/accounts": {
    accounts: [
      {
        ...X_ACCOUNT,
        id: "<connection_id>",
        label: "@yourhandle · X",
        display_name: "Your Name",
        is_default: false,
        can_publish: true,
        suspended: false,
        needs_reconnect: false,
        limits: { text_max: 25000, text_advice: 280, text_unit: "characters", max_parts: 25, media: "per part up to 20 images, or 1 GIF, or 1 video up to 512 MB; no link in part 1" },
        archive: { posts: 0, replies: 0 },
      },
      {
        id: "<connection_id>",
        connection_id: "<connection_id>",
        platform: "bluesky",
        handle: "yourhandle.bsky.social",
        label: "@yourhandle.bsky.social · Bluesky",
        display_name: "Your Name",
        is_default: false,
        can_publish: true,
        suspended: false,
        needs_reconnect: false,
        limits: { text_max: 300, text_unit: "graphemes", max_parts: 25, media: "per part up to 4 images or 1 video up to 286 MB, not mixed" },
        archive: { posts: 0, replies: 0 },
      },
    ],
    default_account: null,
    write_choice:
      "No account named and no default: a write needs connection_id (a draft: connection_ids), or set a default with PUT /api/v1/accounts/{connection_id}/default.",
    hint_id: "write_choice",
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "POST /api/v1/posts": {
    mode: "draft",
    status: "draft",
    post_id: "<post_id>",
    web_url: POST_URL,
    draft: DRAFT,
    acting_as: ACTING_AS,
    preview_url: null,
  },
  "GET /api/v1/drafts": {
    items: [
      {
        id: "<post_id>",
        url: POST_URL,
        status: "draft",
        text: "Hello from the Postory API",
        event_date: "2026-12-01T09:00:00+00:00",
        created_via: "api",
        target: X_ACCOUNT,
      },
    ],
    has_more: true,
    next_cursor: "<next_cursor>",
    acting_as: ACTING_AS,
  },
  "POST /api/v1/drafts/{post_id}/schedule": {
    scheduled_post_id: "<scheduled_post_id>",
    already_scheduled: false,
    status: "pending",
    scheduled_at: "2026-12-01T09:00:00+00:00",
    post_id: "<post_id>",
    connection_id: "<connection_id>",
    note: "Queued. Postory publishes it at that time and notifies the user; it shows on the Postory calendar. A cancel before then returns it to a draft. Revoking this API key cancels it. If AI access is still paused when it is due, it is skipped.",
    credits: 0,
    acting_as: ACTING_AS,
    preview_url: null,
  },
  "GET /api/v1/deliveries": {
    items: [
      {
        id: "<scheduled_post_id>",
        post_id: "<post_id>",
        text: "Hello from the Postory API",
        part_count: 1,
        scheduled_at: "2026-12-01T09:00:00+00:00",
        status: "pending",
        mode: "auto",
        created_via: "api",
      },
    ],
    has_more: false,
    account: { id: "<connection_id>", platform: "x", handle: "yourhandle" },
    acting_as: ACTING_AS,
  },
  "PUT /api/v1/accounts/{connection_id}/default": {
    default_account: { ...X_ACCOUNT, label: "@yourhandle · X" },
    acting_as: ACTING_AS,
  },
  "DELETE /api/v1/accounts/default": {
    default_account: null,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "GET /api/v1/archive/search/posts": {
    items: [{ ...SAVED_POST, similarity: 0.56 }],
    limit_reached: true,
    freshness: freshness("posts"),
    acting_as: ACTING_AS,
  },
  "GET /api/v1/archive/search/replies": {
    items: [{ ...SAVED_REPLY, parent: REPLY_PARENT, is_nested: false, metrics_as_of: METRICS_AT, similarity: 0.443 }],
    limit_reached: true,
    freshness: freshness("replies"),
    acting_as: ACTING_AS,
  },
  "GET /api/v1/archive/search/replies-by-parent": {
    items: [
      {
        parent: REPLY_PARENT,
        similarity: 0.339,
        replies: [{ ...SAVED_REPLY, is_nested: false, metrics_as_of: METRICS_AT }],
        replies_total: 1,
        replies_truncated: false,
      },
    ],
    limit_reached: true,
    freshness: freshness("replies"),
    acting_as: ACTING_AS,
  },
  "GET /api/v1/archive/summary": {
    accounts: [
      {
        id: "<connection_id>",
        platform: "x",
        handle: "yourhandle",
        last_updated_at: "2026-11-18T17:15:00+00:00",
        posts: { total: 0, oldest_at: "2026-11-08T17:15:00+00:00", newest_at: "2026-11-17T17:15:00+00:00", without_metrics: 0 },
        replies: { total: 0, oldest_at: "2026-11-14T17:15:00+00:00", newest_at: "2026-11-18T17:15:00+00:00", without_metrics: 0 },
        received_replies: { total: 0, oldest_at: null, newest_at: null },
        voice_refreshed_at: null,
        freshness: {
          posts: { last_refresh_at: IMPORTED_AT, age_hours: 3, stale: true, metrics_refreshed_at: IMPORTED_AT },
          replies: { metrics_refreshed_at: IMPORTED_AT },
          received_replies: { last_refresh_at: IMPORTED_AT, age_hours: 3, stale: true },
          stale: true,
        },
        refreshed_at: IMPORTED_AT,
        cached_until: "2026-11-19T15:00:00+00:00",
        refresh_price: 0,
        last_run: {
          id: "<run_id>",
          kind: "refresh",
          trigger: "mcp",
          mode: null,
          status: "completed",
          completed_at: IMPORTED_AT,
          new: { posts: 2, received_replies: 3 },
          also_saved: { replies: 1 },
          credits_charged: 0,
        },
        active_run: null,
        can_import: { ok: true, reason: null },
        credits_available: 0,
      },
    ],
    acting_as: ACTING_AS,
  },
  // Retired with automatic updates: it answers 422 parameter_retired; the
  // empty answer is the contract's shape, never a settings echo.
  "PATCH /api/v1/imports/settings": {
    acting_as: ACTING_AS,
  },
  "GET /api/v1/insights/performance": {
    stream: "posts",
    period: { since: "2026-10-21T00:00:00+00:00", until: "2026-11-19T17:00:00+00:00", tz: "UTC" },
    totals: { items: 4, views: 9120, likes: 168, replies: 21, reposts: 30, quotes: 0, engagement: 219 },
    averages: { views: 2280, engagement: 54.8, engagement_rate_pct: 2.4 },
    excluded: { no_metrics: 0, no_views: 0 },
    metrics_as_of: { oldest: METRICS_AT, newest: METRICS_AT, early_snapshots: 0, early_oldest_posted_at: null },
    previous: {
      since: "2026-09-21T00:00:00+00:00",
      until: "2026-10-21T00:00:00+00:00",
      totals: { items: 0, views: 0, engagement: 0 },
      averages: { views: null, engagement: null, engagement_rate_pct: null },
      change_pct: { items: null, views: null, engagement: null, engagement_rate: null },
    },
    top: [{ ...TOP_POST, engagement_rate_pct: 2.38 }],
    bottom: [
      {
        id: "1862000000000000004",
        url: "https://x.com/yourhandle/status/1862000000000000004",
        text: "What I learned scheduling a month of posts in one afternoon",
        posted_at: "2026-11-14T17:15:00+00:00",
        views: 960,
        engagement: 25,
        engagement_rate_pct: 2.6,
        media_type: "TEXT",
        metrics_as_of: METRICS_AT,
      },
    ],
    best_weekday: null,
    best_hour: { hour: 17, items: 4, avg_views: 2280, avg_engagement: 54.8, engagement_rate_pct: 2.4 },
    by_weekday: [
      { weekday: "Tue", items: 1, avg_views: 1830, avg_engagement: 51, engagement_rate_pct: 2.79 },
      { weekday: "Wed", items: 1, avg_views: 4120, avg_engagement: 98, engagement_rate_pct: 2.38 },
    ],
    by_hour: [{ hour: 17, items: 4, avg_views: 2280, avg_engagement: 54.8, engagement_rate_pct: 2.4 }],
    by_media_type: { TEXT: { items: 4, avg_views: 2280, avg_engagement: 54.8, engagement_rate_pct: 2.4 } },
    daily: [{ date: "2026-11-11", items: 1, views: 4120, engagement: 98 }],
    observed: { history_since: null, history_incomplete: true, days_with_data: 0, gained: { engagement: null, views: null }, daily: [] },
    freshness: freshness("posts"),
    acting_as: ACTING_AS,
  },
  "GET /api/v1/insights/post-stats": {
    platform: "x",
    platform_post_id: "1862000000000000002",
    stream: "posts",
    url: "https://x.com/yourhandle/status/1862000000000000002",
    posted_at: "2026-11-11T17:15:00+00:00",
    text: "Small teams win on speed, not budget.",
    totals: { likes: 75, reposts: 14, replies: 9, quotes: 0, engagement: 98, views: 4120, engagement_rate_pct: 2.38 },
    metrics_as_of: METRICS_AT,
    days: 30,
    daily: [],
    history_since: null,
    acting_as: ACTING_AS,
  },
  "GET /api/v1/insights/voice-profile": {
    voice_ready: false,
    voice_corpus: { posts: 4, replies: 0 },
    voice_refreshed_at: null,
    bio: { text: null, source: "x_bio" },
    writer_instructions: null,
    voice_matching: true,
    style: {
      avg_length: 51.2,
      emoji_per_post: 0,
      hashtag_per_post: 0,
      mention_per_post: 0,
      link_per_post: 0,
      pct_all_caps: 0,
      summary: "No overuse of emojis, hashtags or links in these posts, and length is reasonable.",
      source: "recent_posts",
      sample_size: 4,
    },
    examples: [{ id: TOP_POST.id, text: TOP_POST.text, posted_at: TOP_POST.posted_at, engagement: 98 }],
    freshness: freshness("posts"),
    acting_as: ACTING_AS,
  },
  "POST /api/v1/insights/voice-profile/quote": {
    account: { id: "<connection_id>", platform: "x", handle: "yourhandle" },
    price_credits: 0,
    balance_credits: 0,
    writing_profile_built_at: "2026-11-02T09:14:00+00:00",
    status: "quote",
    replaces: "The automatic writing profile and bio, built by a model from the newest 50 posts; the posting language is read again from them unless the user set it.",
    keeps: "The writer instructions and saved posts.",
    confirmation_token: "<confirmation_token>",
    expires_in: 600,
    approval_status: "needs_chat_yes",
    note: "Show the user the price and what the rebuild replaces; call POST /api/v1/insights/voice-profile/refresh with only this confirmation_token after their explicit yes.",
    hint_id: "voice_quote",
    acting_as: ACTING_AS,
  },
  "POST /api/v1/insights/voice-profile/refresh": {
    run_id: "<run_id>",
    status: "completed",
    account: { id: "<connection_id>", platform: "x", handle: "yourhandle" },
    credits_charged: 0,
    writing_profile_built_at: "2026-11-29T12:00:00+00:00",
    note: "The writing profile was rebuilt; GET /api/v1/insights/voice-profile reads it.",
    hint_id: "voice_built",
    next: "GET /api/v1/insights/voice-profile",
    joined: false,
    acting_as: ACTING_AS,
  },
  "POST /api/v1/videos/quote": {
    status: "quote",
    price_credits: 0,
    balance_credits: 0,
    model: { id: "x-ai/grok-imagine-video-1.5-lite", label: "Grok Imagine Lite" },
    aspect_ratio: "16:9",
    duration: 5,
    resolution: "480p",
    sound: true,
    destination: { type: "library", folder: null, url: `${API_ORIGIN}/media-library` },
    takes: "about 2 min",
    models: [VIDEO_MODEL],
    confirmation_token: "<confirmation_token>",
    expires_in: 600,
    approval_status: "needs_chat_yes",
    note: "Show the user the price and how long it takes (`takes`); call POST /api/v1/videos with only this confirmation_token after their explicit yes.",
    hint_id: "video_quote",
    acting_as: ACTING_AS,
  },
  "POST /api/v1/videos": { ...VIDEO_START, status: "pending", credits_charged: 0, next: "GET /api/v1/videos/<generation_id>", acting_as: ACTING_AS },
  "GET /api/v1/videos/{generation_id}": VIDEO_ANSWER,
  "POST /api/v1/voices/quote": {
    status: "quote",
    service: "elevenlabs",
    service_name: "ElevenLabs",
    description: "Woman, about 25. Warm and bright, a light American accent, an easy pace, as if she talks to a friend.",
    text: "Okay, honestly, I did not believe in these serums at all. But after three weeks my skin really looks more even. Let me show you.",
    language: "en",
    samples: 3,
    takes_seconds: 20,
    price_credits: 0,
    confirmation_token: "<confirmation_token>",
    expires_in: 600,
    acting_as: ACTING_AS,
  },
  "POST /api/v1/voices": {
    status: "succeeded",
    service: "elevenlabs",
    service_name: "ElevenLabs",
    voices: [
      { asset_id: "<asset_id>", name: "ElevenLabs voice 1.mp3", url: "<file_url>", duration_seconds: 8.2, fits: true },
    ],
    acting_as: ACTING_AS,
  },
  "POST /api/v1/drafts/{post_id}/archive": {
    id: "<post_id>",
    status: "archived",
    message: "Post was moved to archive",
    archive_url: `${API_ORIGIN}/calendar?view=list&status=archived`,
    note: "POST /api/v1/drafts/<post_id>/restore or the Postory Archive (archive_url) restores it. DELETE /api/v1/drafts/<post_id> deletes it permanently if it was never published.",
    hint_id: "delete_in_archive",
    acting_as: ACTING_AS,
  },
  "DELETE /api/v1/drafts/{post_id}": { deleted: true, id: "<post_id>", acting_as: ACTING_AS },
  "POST /api/v1/drafts/{post_id}/media/from-url": {
    draft: draftWithMedia(),
    media: { ...MEDIA, alt_text: "Mountain lake" },
    acting_as: ACTING_AS,
  },
  "POST /api/v1/media-library/from-url": {
    status: "saved",
    asset: {
      asset_id: "<asset_id>", type: "image", mime_type: "image/jpeg", size_bytes: 184320, file_name: "lake.jpg",
      url: "https://media.example.com/<file>.jpg", width: 1600, height: 1067,
    },
    library_url: `${API_ORIGIN}/media-library`,
    acting_as: ACTING_AS,
  },
  "POST /api/v1/drafts/{post_id}/media/from-library": {
    draft: draftWithMedia(),
    media: { ...MEDIA, alt_text: "Mountain lake" },
    acting_as: ACTING_AS,
  },
  "POST /api/v1/media/{media_id}/attach": {
    draft: draftWithMedia(),
    media: { ...MEDIA, mime_type: "image/png", size_bytes: 184320, file_name: "photo.png", alt_text: null },
    acting_as: ACTING_AS,
  },
  "PATCH /api/v1/drafts/{post_id}/media/{media_id}": {
    draft: draftWithMedia(),
    media: { id: "<media_id>", alt_text: "A lake below a mountain" },
    acting_as: ACTING_AS,
  },
  "DELETE /api/v1/drafts/{post_id}/media/{media_id}": {
    draft: DRAFT,
    removed: { id: "<media_id>" },
    acting_as: ACTING_AS,
  },
  "GET /api/v1/labels": {
    labels: [LABEL],
    count: 1,
    colors: ["idle", "ink", "spot", "spot-2", "run", "wait", "block", "surface-lavender", "surface-mint", "surface-sage", "surface-blush"],
    default_color: "idle",
    limit: 50,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "POST /api/v1/labels": { label: LABEL, created: true, acting_as: { postory: "you@example.com", plan: "free" } },
  "PATCH /api/v1/labels/{label}": {
    label: { ...LABEL, name: "Launch week", color: "run" },
    created: false,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "DELETE /api/v1/labels/{label}": {
    ...LABEL,
    deleted: true,
    removed_from_posts: 3,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "GET /api/v1/skills": {
    skills: [SKILL],
    count: 1,
    limit: 50,
    skills_url: SKILLS_URL,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "GET /api/v1/skills/{skill}": {
    skill: SKILL,
    skills_url: SKILLS_URL,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "POST /api/v1/skills": {
    skill: SKILL,
    created: true,
    skills_url: SKILLS_URL,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "PATCH /api/v1/skills/{skill}": {
    skill: { ...SKILL, always: true },
    created: false,
    skills_url: SKILLS_URL,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "DELETE /api/v1/skills/{skill}": {
    id: "<skill_id>",
    slug: "launch-voice",
    name: "Launch voice",
    deleted: true,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "GET /api/v1/elements": {
    items: [ELEMENT],
    count: 1,
    limit: 100,
    elements_url: ELEMENTS_URL,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "GET /api/v1/elements/{item}": {
    item: ELEMENT,
    elements_url: ELEMENTS_URL,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "POST /api/v1/elements": {
    item: ELEMENT,
    created: true,
    elements_url: ELEMENTS_URL,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "PATCH /api/v1/elements/{item}": {
    item: { ...ELEMENT, text: "Acme, the scheduling app for teams of five" },
    created: false,
    elements_url: ELEMENTS_URL,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "DELETE /api/v1/elements/{item}": {
    id: "<item_id>",
    slug: "our-product",
    name: "Our product",
    deleted: true,
    acting_as: { postory: "you@example.com", plan: "free" },
  },
  "GET /api/v1/tool-connectors": {
    connections: [TOOL_CONNECTION],
    count: 1,
    limit: 10,
    catalog: [
      {
        slug: "notion",
        name: "Notion",
        description: "Turn your notes, docs and content calendars into posts.",
        connection_id: "<connection_id>",
      },
      { slug: "canva", name: "Canva", description: "Find your designs and brand assets for a post.", connection_id: null },
    ],
    settings_url: TOOL_CONNECTORS_URL,
    acting_as: ACTING_AS_USER,
  },
  "GET /api/v1/tool-connectors/link/{slug}": {
    slug: "canva",
    name: "Canva",
    connect_url: `${TOOL_CONNECTORS_URL}?connect=canva`,
    connection_id: null,
    status: null,
    limit_reached: false,
    limit: 10,
    acting_as: ACTING_AS_USER,
  },
  "PATCH /api/v1/tool-connectors/{connection_id}": {
    connection: { ...TOOL_CONNECTION, enabled: false },
    changed: ["enabled"],
    acting_as: ACTING_AS_USER,
  },
  "DELETE /api/v1/tool-connectors/{connection_id}": {
    connection_id: "<connection_id>",
    slug: "notion",
    name: "Notion",
    disconnected: true,
    revoked_at_server: true,
    acting_as: ACTING_AS_USER,
  },
  "GET /api/v1/tool-connectors/activity": {
    items: [
      {
        type: "call",
        id: "<call_id>",
        connection_id: "<connection_id>",
        connection_name: "Notion",
        created_at: "2026-12-01T09:05:00+00:00",
        tool: "notion-search",
        kind: "read",
        decision: "auto",
        status: "ok",
        duration_ms: 1322,
        error_code: null,
      },
      {
        type: "event",
        id: "<event_id>",
        connection_id: "<connection_id>",
        connection_name: "Notion",
        created_at: "2026-12-01T09:00:00+00:00",
        event: "connected",
      },
    ],
    next_offset: null,
    acting_as: ACTING_AS_USER,
  },
};

/** POST /api/v1/posts with `mode: "now"` and no `confirm`: the preview, price and token (/docs/api/post-modes). */
export const NOW_ANSWER = {
  mode: "now",
  status: "needs_confirmation",
  post_id: "<post_id>",
  web_url: POST_URL,
  draft: { id: "<post_id>", status: "draft", connection_id: "<connection_id>", platform: "x" },
  needs_confirmation: true,
  preflight: {
    ok: true,
    issues: [],
    warnings: [],
    preview: {
      account: { ...X_ACCOUNT, display_name: "Your Name" },
      kind: "publish",
      post_id: "<post_id>",
      parts: [{ n: 1, text: "Shipping v2 today.", chars: 18, media: 0, media_ids: [], attachments: [] }],
      share_with_followers: true,
    },
    cost: {
      credits_per_delivery: 0,
      direct_publishes: { used: 0, limit: null, reset_at: "2026-12-19T09:00:00+00:00" },
      account_posts_in_24h: 0,
      account_daily_cap: 30,
    },
    confirmation_token: "<confirmation_token>",
    approval_required: false,
    approval_status: "not_required",
    note: "No approval step for an API key: publish with POST /api/v1/drafts/{post_id}/publish and this confirmation_token.",
    expires_in: 600,
  },
  acting_as: ACTING_AS,
  preview_url: null,
};

export const AUTH_HEADER = "Authorization: Bearer pst_…";
export const IDEMPOTENCY_HEADER = "Idempotency-Key: <any unique string>";

/** The four `mode` bodies of POST /api/v1/posts (/docs/api/post-modes). */
export const MODE_BODIES = {
  draft: `{"parts": [{"text": "…"}], "mode": "draft", "connection_ids": ["<connection_id>"]}`,
  schedule: `{"parts": [{"text": "…"}], "mode": "schedule", "scheduled_at": "<ISO time 2 min–30 days ahead>", "connection_ids": ["<connection_id>"]}`,
  queue: `{"parts": [{"text": "…"}], "mode": "queue", "connection_ids": ["<connection_id>"]}`,
  now: `{"parts": [{"text": "…"}], "mode": "now", "connection_ids": ["<connection_id>"]}`,
} as const;

export type PostMode = keyof typeof MODE_BODIES;

/** What a refusal looks like (/docs/api/errors). */
export const PROBLEM_EXAMPLE = JSON.stringify(
  {
    type: `${PROBLEM_TYPE_BASE}scope_required`,
    title: "Scope required",
    status: 403,
    code: "scope_required",
    message:
      'This API key does not have the "Publish & schedule posts to your connected channels" permission. Turn on "Publish & schedule posts to your connected channels" for this key in Postory under Settings → API keys → Edit permissions, then retry.',
    required_scope: "postory:publish",
  },
  null,
  2
);

/** The request a webhook receiver gets (/docs/api/webhooks). */
export const WEBHOOK_ENVELOPE = `POST /your-endpoint
content-type: application/json
webhook-id: 6f1c0e0a-…            (the event id; the same on every retry)
webhook-timestamp: 1763150400
webhook-signature: v1,K5oZfzN95Z9UVu1EsfQmfVNQhnkZ2pj9o9NDN/H/pI4=

{"id": "6f1c0e0a-…", "type": "post.published", "timestamp": "2026-11-14T20:00:00Z", "data": {…}}`;

export const WEBHOOK_VERIFY_NODE = `import crypto from "node:crypto";

// secret: "whsec_…" from Postory; body: the raw request body (a string, unparsed).
export function verify(secret, headers, body) {
  const id = headers["webhook-id"];
  const ts = headers["webhook-timestamp"];
  if (Math.abs(Date.now() / 1000 - Number(ts)) > 300) return false; // more than 5 minutes off
  const key = Buffer.from(secret.slice("whsec_".length), "base64");
  const expected = crypto.createHmac("sha256", key).update(\`\${id}.\${ts}.\${body}\`).digest("base64");
  return headers["webhook-signature"].split(" ").some((part) => {
    const [version, signature] = part.split(",");
    return version === "v1" && signature.length === expected.length &&
      crypto.timingSafeEqual(Buffer.from(signature), Buffer.from(expected));
  });
}`;

export const WEBHOOK_VERIFY_PYTHON = `# pip install standardwebhooks
from standardwebhooks import Webhook

payload = Webhook("whsec_…").verify(raw_body, headers)  # raises on a bad signature or an old timestamp`;

/** Snippet labels that are names, not copy. */
export const CODE_LABELS = {
  curl: "curl",
  node: "Node.js",
  python: "Python",
  json: "JSON",
  problem: "application/problem+json",
} as const;
