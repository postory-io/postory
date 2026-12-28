/**
 * The words of every per-account network setting (`NetworkSettingsPanel`), as a
 * static descriptor table: one literal `{ id, defaultMessage }` per field and
 * option, so `locales/callSites.test.ts` sees each id. The fields themselves come
 * from the network's settings JSON Schema (`GET /api/networks`); the cross-stack
 * suite `networkSettingsMessages.test.ts` checks every field and enum value of
 * `back/contracts/networks.json` has its words here.
 */
import type { MessageDescriptor } from "react-intl"

export interface SettingWords {
  label: MessageDescriptor
  help?: MessageDescriptor
  /** Enum (or enum-array item) value → its label. */
  options?: Record<string, MessageDescriptor>
}

const WHO_CAN_REPLY = { id: "posts.platform_settings.who_can_reply", defaultMessage: "Who can reply" }
const FIRST_PART_HELP = {
  id: "posts.platform_settings.first_part_help",
  defaultMessage: "Set on the first post; the rest of a thread follows it.",
}
const EVERYONE = { id: "posts.platform_settings.option.everyone", defaultMessage: "Everyone" }
const ACCOUNTS_YOU_FOLLOW = {
  id: "posts.platform_settings.option.accounts_you_follow",
  defaultMessage: "Accounts you follow",
}
const MENTIONED_ONLY = {
  id: "posts.platform_settings.option.mentioned_only",
  defaultMessage: "Only accounts you mention",
}
const YOUR_FOLLOWERS = { id: "posts.platform_settings.option.your_followers", defaultMessage: "Your followers" }
const POST_TYPE = { id: "posts.platform_settings.post_type", defaultMessage: "Post type" }
const TYPE_POST = { id: "posts.platform_settings.option.type_post", defaultMessage: "Post" }
const TYPE_REEL = { id: "posts.platform_settings.option.type_reel", defaultMessage: "Reel" }
/** A video's cover picture (`cover` widget) and frame (`cover_frame`) on the networks that take one. */
const VIDEO_COVER: SettingWords = {
  label: { id: "posts.platform_settings.cover", defaultMessage: "Cover" },
  help: { id: "posts.platform_settings.cover_help_video", defaultMessage: "Shown before the video plays." },
}
const COVER_FRAME: SettingWords = {
  label: { id: "posts.platform_settings.cover_frame", defaultMessage: "Cover frame" },
  help: { id: "posts.platform_settings.cover_frame_help", defaultMessage: "Used when no cover picture is set." },
}

/** Keyed `<platform>.<field>`, the field as its schema names it. */
export const NETWORK_SETTING_WORDS: Record<string, SettingWords> = {
  "x.community_id": {
    label: { id: "posts.platform_settings.community", defaultMessage: "Community" },
    help: { id: "posts.platform_settings.community_help", defaultMessage: "Post into an X Community: paste its link or ID." },
  },
  "x.share_with_followers": {
    label: { id: "posts.platform_settings.share_with_followers", defaultMessage: "Share with followers" },
    help: {
      id: "posts.platform_settings.share_with_followers_help",
      defaultMessage: "Also show the Community post on your profile.",
    },
  },
  "x.reply_settings": {
    label: WHO_CAN_REPLY,
    help: FIRST_PART_HELP,
    options: {
      everyone: EVERYONE,
      following: ACCOUNTS_YOU_FOLLOW,
      mentionedUsers: MENTIONED_ONLY,
      subscribers: { id: "posts.platform_settings.option.x_subscribers", defaultMessage: "Your subscribers" },
      verified: { id: "posts.platform_settings.option.verified", defaultMessage: "Verified accounts" },
    },
  },
  "threads.topic_tag": {
    label: { id: "posts.platform_settings.topic", defaultMessage: "Topic" },
    help: { id: "posts.platform_settings.topic_help", defaultMessage: "One topic tag shown with the post." },
  },
  "threads.is_ghost": {
    label: { id: "posts.platform_settings.ghost", defaultMessage: "Ghost post" },
    help: {
      id: "posts.platform_settings.ghost_help",
      defaultMessage: "Disappears after 24 hours. Text only, one post.",
    },
  },
  "threads.reply_control": {
    label: WHO_CAN_REPLY,
    help: FIRST_PART_HELP,
    options: {
      everyone: EVERYONE,
      accounts_you_follow: ACCOUNTS_YOU_FOLLOW,
      mentioned_only: MENTIONED_ONLY,
      parent_post_author_only: { id: "posts.platform_settings.option.only_you", defaultMessage: "Only you" },
      followers_only: YOUR_FOLLOWERS,
    },
  },
  "bluesky.reply_gate": {
    label: WHO_CAN_REPLY,
    help: FIRST_PART_HELP,
    options: {
      everyone: EVERYONE,
      nobody: { id: "posts.platform_settings.option.nobody", defaultMessage: "No one" },
      custom: { id: "posts.platform_settings.option.custom", defaultMessage: "Selected groups" },
    },
  },
  "bluesky.reply_allow": {
    label: { id: "posts.platform_settings.reply_allow", defaultMessage: "Allow replies from" },
    options: {
      mention: MENTIONED_ONLY,
      follower: YOUR_FOLLOWERS,
      following: ACCOUNTS_YOU_FOLLOW,
    },
  },
  "bluesky.allow_quotes": {
    label: { id: "posts.platform_settings.allow_quotes", defaultMessage: "Allow quote posts" },
    help: FIRST_PART_HELP,
  },
  "instagram.post_type": {
    label: POST_TYPE,
    options: {
      post: TYPE_POST,
      carousel: { id: "posts.platform_settings.option.type_carousel", defaultMessage: "Carousel" },
      reel: TYPE_REEL,
      story: { id: "posts.platform_settings.option.type_story", defaultMessage: "Story" },
    },
  },
  "instagram.collaborators": {
    label: { id: "posts.platform_settings.collaborators", defaultMessage: "Collaborators" },
    help: {
      id: "posts.platform_settings.collaborators_help",
      defaultMessage: "Up to 3 Instagram accounts invited to share the post.",
    },
  },
  "instagram.share_to_feed": {
    label: { id: "posts.platform_settings.share_to_feed", defaultMessage: "Also show in feed" },
  },
  "pinterest.thumbnail_media_id": VIDEO_COVER,
  "pinterest.video_cover_timestamp_ms": COVER_FRAME,
  "facebook.thumbnail_media_id": VIDEO_COVER,
  "linkedin.thumbnail_media_id": VIDEO_COVER,
  "telegram.thumbnail_media_id": VIDEO_COVER,
  "mastodon.thumbnail_media_id": VIDEO_COVER,
  "instagram.thumbnail_media_id": {
    label: { id: "posts.platform_settings.cover", defaultMessage: "Cover" },
    help: { id: "posts.platform_settings.cover_help_reel", defaultMessage: "Shown on your Reels tab · JPEG, PNG or WebP, 9:16" },
  },
  "instagram.video_cover_timestamp_ms": COVER_FRAME,
  "instagram.trial_reel": {
    label: { id: "posts.platform_settings.trial_reel", defaultMessage: "Trial reel" },
    help: {
      id: "posts.platform_settings.trial_reel_help",
      defaultMessage: "Shown only to people who don't follow you. Needs a public account with 200+ followers.",
    },
    options: {
      off: { id: "posts.platform_settings.option.trial_off", defaultMessage: "Off" },
      auto: { id: "posts.platform_settings.option.trial_auto", defaultMessage: "Share with followers if it performs well" },
      manual: { id: "posts.platform_settings.option.trial_manual", defaultMessage: "I'll share it in the Instagram app" },
    },
  },
  "tiktok.post_type": {
    label: POST_TYPE,
    options: { video: { id: "connectors.rules.video", defaultMessage: "Video" }, photo: { id: "connectors.rules.photo", defaultMessage: "Photo post" } },
  },
  "tiktok.photo_title": {
    label: { id: "tiktok.review.photo_title", defaultMessage: "Title" },
  },
  "tiktok.post_mode": {
    label: { id: "tiktok.review.delivery", defaultMessage: "How to post" },
    options: {
      DIRECT_POST: { id: "tiktok.review.direct", defaultMessage: "Post directly" },
      MEDIA_UPLOAD: { id: "tiktok.review.inbox", defaultMessage: "Send to TikTok inbox to finish editing" },
    },
  },
  "tiktok.privacy_level": {
    label: { id: "posts.platform_settings.audience", defaultMessage: "Audience" },
    options: {
      PUBLIC_TO_EVERYONE: { id: "tiktok.review.privacy_everyone", defaultMessage: "Everyone" },
      MUTUAL_FOLLOW_FRIENDS: { id: "tiktok.review.privacy_friends", defaultMessage: "Friends" },
      FOLLOWER_OF_CREATOR: { id: "tiktok.review.privacy_followers", defaultMessage: "Followers" },
      SELF_ONLY: { id: "tiktok.review.privacy_only_me", defaultMessage: "Only me" },
    },
  },
  "tiktok.allow_comment": { label: { id: "tiktok.review.comment", defaultMessage: "Comment" } },
  "tiktok.allow_duet": { label: { id: "tiktok.review.duet", defaultMessage: "Duet" } },
  "tiktok.allow_stitch": { label: { id: "tiktok.review.stitch", defaultMessage: "Stitch" } },
  "tiktok.photo_cover_index": { label: { id: "tiktok.review.cover", defaultMessage: "Cover" } },
  "tiktok.video_cover_timestamp_ms": { label: { id: "tiktok.review.cover", defaultMessage: "Cover" } },
  "tiktok.is_aigc": { label: { id: "tiktok.review.ai", defaultMessage: "AI-generated content" } },
  "tiktok.brand_organic_toggle": { label: { id: "tiktok.review.brand", defaultMessage: "Your brand" } },
  "tiktok.brand_content_toggle": { label: { id: "tiktok.review.partner", defaultMessage: "Branded content" } },
  "facebook.post_type": {
    label: POST_TYPE,
    options: { post: TYPE_POST, reel: TYPE_REEL },
  },
  "pinterest.board_id": {
    label: { id: "posts.platform_settings.board", defaultMessage: "Board" },
  },
  "pinterest.title": {
    label: { id: "posts.platform_settings.pin_title", defaultMessage: "Title" },
  },
  "pinterest.link": {
    label: { id: "posts.platform_settings.pin_link", defaultMessage: "Link" },
    help: { id: "posts.platform_settings.pin_link_help", defaultMessage: "Where the Pin leads when tapped." },
  },
  "snapchat.post_type": {
    label: POST_TYPE,
    options: {
      spotlight: { id: "posts.platform_settings.option.snapchat_spotlight", defaultMessage: "Spotlight" },
      story: { id: "posts.platform_settings.option.snapchat_story", defaultMessage: "Story" },
      saved_story: { id: "posts.platform_settings.option.snapchat_saved_story", defaultMessage: "Saved Story" },
    },
  },
  "snapchat.title": {
    label: { id: "posts.platform_settings.pin_title", defaultMessage: "Title" },
  },
  "snapchat.link": {
    label: { id: "posts.platform_settings.pin_link", defaultMessage: "Link" },
    help: { id: "posts.platform_settings.snap_link_help", defaultMessage: "Only on a vertical 9:16 video." },
  },
  "snapchat.story_duration": {
    label: { id: "posts.platform_settings.story_duration", defaultMessage: "Visible for" },
    options: {
      ONE_DAY: { id: "posts.platform_settings.option.snapchat_one_day", defaultMessage: "1 day" },
      TWO_DAYS: { id: "posts.platform_settings.option.snapchat_two_days", defaultMessage: "2 days" },
      THREE_DAYS: { id: "posts.platform_settings.option.snapchat_three_days", defaultMessage: "3 days" },
      ONE_WEEK: { id: "posts.platform_settings.option.snapchat_one_week", defaultMessage: "1 week" },
    },
  },
  "snapchat.locale": {
    label: { id: "posts.platform_settings.video_language", defaultMessage: "Video language" },
    options: {
      en_US: { id: "posts.platform_settings.option.snapchat_locale_en", defaultMessage: "English" },
      es_ES: { id: "posts.platform_settings.option.snapchat_locale_es", defaultMessage: "Spanish" },
      de_DE: { id: "posts.platform_settings.option.snapchat_locale_de", defaultMessage: "German" },
      fr_FR: { id: "posts.platform_settings.option.snapchat_locale_fr", defaultMessage: "French" },
      it_IT: { id: "posts.platform_settings.option.snapchat_locale_it", defaultMessage: "Italian" },
      pt_BR: { id: "posts.platform_settings.option.snapchat_locale_pt", defaultMessage: "Portuguese (Brazil)" },
      nl_NL: { id: "posts.platform_settings.option.snapchat_locale_nl", defaultMessage: "Dutch" },
      pl_PL: { id: "posts.platform_settings.option.snapchat_locale_pl", defaultMessage: "Polish" },
      cs_CZ: { id: "posts.platform_settings.option.snapchat_locale_cs", defaultMessage: "Czech" },
      uk_UA: { id: "posts.platform_settings.option.snapchat_locale_uk", defaultMessage: "Ukrainian" },
      ru_RU: { id: "posts.platform_settings.option.snapchat_locale_ru", defaultMessage: "Russian" },
      tr_TR: { id: "posts.platform_settings.option.snapchat_locale_tr", defaultMessage: "Turkish" },
      he_IL: { id: "posts.platform_settings.option.snapchat_locale_he", defaultMessage: "Hebrew" },
      ar_SA: { id: "posts.platform_settings.option.snapchat_locale_ar", defaultMessage: "Arabic" },
      id_ID: { id: "posts.platform_settings.option.snapchat_locale_id", defaultMessage: "Indonesian" },
      vi_VN: { id: "posts.platform_settings.option.snapchat_locale_vi", defaultMessage: "Vietnamese" },
      th_TH: { id: "posts.platform_settings.option.snapchat_locale_th", defaultMessage: "Thai" },
      zh_CN: { id: "posts.platform_settings.option.snapchat_locale_zh", defaultMessage: "Chinese (Simplified)" },
      ja_JP: { id: "posts.platform_settings.option.snapchat_locale_ja", defaultMessage: "Japanese" },
      ko_KR: { id: "posts.platform_settings.option.snapchat_locale_ko", defaultMessage: "Korean" },
    },
  },
  "google_business.post_type": {
    label: POST_TYPE,
    options: {
      update: { id: "posts.platform_settings.option.type_update", defaultMessage: "Update" },
      event: { id: "posts.platform_settings.option.type_event", defaultMessage: "Event" },
      offer: { id: "posts.platform_settings.option.type_offer", defaultMessage: "Offer" },
    },
  },
  "google_business.call_to_action": {
    label: { id: "posts.platform_settings.call_to_action", defaultMessage: "Button" },
    options: {
      NONE: { id: "posts.platform_settings.option.cta_none", defaultMessage: "None" },
      BOOK: { id: "posts.platform_settings.option.cta_book", defaultMessage: "Book" },
      ORDER: { id: "posts.platform_settings.option.cta_order", defaultMessage: "Order online" },
      SHOP: { id: "posts.platform_settings.option.cta_shop", defaultMessage: "Buy" },
      LEARN_MORE: { id: "posts.platform_settings.option.cta_learn_more", defaultMessage: "Learn more" },
      SIGN_UP: { id: "posts.platform_settings.option.cta_sign_up", defaultMessage: "Sign up" },
      CALL: { id: "posts.platform_settings.option.cta_call", defaultMessage: "Call now" },
    },
  },
  "google_business.call_to_action_url": {
    label: { id: "posts.platform_settings.call_to_action_url", defaultMessage: "Button link" },
  },
  "google_business.event_title": {
    label: { id: "posts.platform_settings.event_title", defaultMessage: "Title" },
  },
  "google_business.event_start": {
    label: { id: "posts.platform_settings.event_start", defaultMessage: "Starts" },
  },
  "google_business.event_end": {
    label: { id: "posts.platform_settings.event_end", defaultMessage: "Ends" },
  },
  "google_business.offer_coupon_code": {
    label: { id: "posts.platform_settings.offer_coupon_code", defaultMessage: "Coupon code" },
  },
  "google_business.offer_redeem_url": {
    label: { id: "posts.platform_settings.offer_redeem_url", defaultMessage: "Redeem link" },
  },
  "google_business.offer_terms": {
    label: { id: "posts.platform_settings.offer_terms", defaultMessage: "Terms" },
  },
  "mastodon.visibility": {
    label: { id: "posts.platform_settings.visibility", defaultMessage: "Visibility" },
    options: {
      public: { id: "posts.platform_settings.option.visibility_public", defaultMessage: "Public" },
      unlisted: { id: "posts.platform_settings.option.visibility_unlisted", defaultMessage: "Quiet public" },
      private: { id: "posts.platform_settings.option.visibility_private", defaultMessage: "Followers only" },
    },
  },
  "mastodon.spoiler_text": {
    label: { id: "posts.platform_settings.content_warning", defaultMessage: "Content warning" },
    help: {
      id: "posts.platform_settings.content_warning_help",
      defaultMessage: "Hides the post behind this line until tapped.",
    },
  },
  "telegram.silent": {
    label: { id: "posts.platform_settings.silent", defaultMessage: "Send silently" },
    help: { id: "posts.platform_settings.silent_help", defaultMessage: "Members get it with no sound." },
  },
  "telegram.disable_link_preview": {
    label: { id: "posts.platform_settings.disable_link_preview", defaultMessage: "No link preview" },
  },
  "telegram.protect_content": {
    label: { id: "posts.platform_settings.protect_content", defaultMessage: "Protect content" },
    help: { id: "posts.platform_settings.protect_content_help", defaultMessage: "No forwarding or saving." },
  },
  "discord.channel_id": {
    label: { id: "posts.platform_settings.discord_channel", defaultMessage: "Channel" },
  },
  "discord.silent": {
    label: { id: "posts.platform_settings.silent", defaultMessage: "Send silently" },
    help: { id: "posts.platform_settings.silent_help", defaultMessage: "Members get it with no sound." },
  },
  "discord.disable_link_preview": {
    label: { id: "posts.platform_settings.disable_link_preview", defaultMessage: "No link preview" },
  },
  "youtube.title": {
    label: { id: "posts.platform_settings.video_title", defaultMessage: "Title" },
  },
  "youtube.privacy_status": {
    label: { id: "posts.platform_settings.visibility", defaultMessage: "Visibility" },
    options: {
      public: { id: "posts.platform_settings.option.youtube_public", defaultMessage: "Public" },
      unlisted: { id: "posts.platform_settings.option.youtube_unlisted", defaultMessage: "Unlisted" },
      private: { id: "posts.platform_settings.option.youtube_private", defaultMessage: "Private" },
    },
  },
  "youtube.made_for_kids": {
    label: { id: "posts.platform_settings.made_for_kids", defaultMessage: "Made for kids" },
    help: {
      id: "posts.platform_settings.made_for_kids_help",
      defaultMessage: "YouTube asks this for every video.",
    },
    options: {
      true: { id: "posts.platform_settings.option.made_for_kids_yes", defaultMessage: "Yes" },
      false: { id: "posts.platform_settings.option.made_for_kids_no", defaultMessage: "No" },
    },
  },
  "youtube.thumbnail_media_id": {
    label: { id: "posts.platform_settings.cover", defaultMessage: "Cover" },
    help: { id: "posts.platform_settings.cover_help", defaultMessage: "Custom thumbnail · JPEG or PNG, 1280×720 recommended (Shorts: 1080×1920)" },
  },
  "youtube.has_paid_product_placement": {
    label: { id: "posts.platform_settings.paid_promotion", defaultMessage: "Contains paid promotion" },
  },
  "youtube.tags": {
    label: { id: "posts.platform_settings.tags", defaultMessage: "Tags" },
  },
  "youtube.category_id": {
    label: { id: "posts.platform_settings.category", defaultMessage: "Category" },
    options: {
      "1": { id: "posts.platform_settings.option.youtube_category_1", defaultMessage: "Film & Animation" },
      "2": { id: "posts.platform_settings.option.youtube_category_2", defaultMessage: "Autos & Vehicles" },
      "10": { id: "posts.platform_settings.option.youtube_category_10", defaultMessage: "Music" },
      "15": { id: "posts.platform_settings.option.youtube_category_15", defaultMessage: "Pets & Animals" },
      "17": { id: "posts.platform_settings.option.youtube_category_17", defaultMessage: "Sports" },
      "19": { id: "posts.platform_settings.option.youtube_category_19", defaultMessage: "Travel & Events" },
      "20": { id: "posts.platform_settings.option.youtube_category_20", defaultMessage: "Gaming" },
      "22": { id: "posts.platform_settings.option.youtube_category_22", defaultMessage: "People & Blogs" },
      "23": { id: "posts.platform_settings.option.youtube_category_23", defaultMessage: "Comedy" },
      "24": { id: "posts.platform_settings.option.youtube_category_24", defaultMessage: "Entertainment" },
      "25": { id: "posts.platform_settings.option.youtube_category_25", defaultMessage: "News & Politics" },
      "26": { id: "posts.platform_settings.option.youtube_category_26", defaultMessage: "Howto & Style" },
      "27": { id: "posts.platform_settings.option.youtube_category_27", defaultMessage: "Education" },
      "28": { id: "posts.platform_settings.option.youtube_category_28", defaultMessage: "Science & Technology" },
      "29": { id: "posts.platform_settings.option.youtube_category_29", defaultMessage: "Nonprofits & Activism" },
    },
  },
  "youtube.notify_subscribers": {
    label: { id: "posts.platform_settings.notify_subscribers", defaultMessage: "Notify subscribers" },
  },
}

/** Why a field is off: its `x-postory-requires` condition, by code. */
export const REQUIREMENT_WORDS: Record<string, MessageDescriptor> = {
  single_part: { id: "posts.platform_settings.requires_single_part", defaultMessage: "Only for a single post, not a thread" },
  no_media: { id: "posts.platform_settings.requires_no_media", defaultMessage: "Only for a post without media" },
}

/** The panel's title per network. Messages with placeholders stay inline at their call. */
export const PANEL_WORDS = {
  x: { id: "posts.platform_settings.x", defaultMessage: "X settings" },
  threads: { id: "posts.platform_settings.threads", defaultMessage: "Threads settings" },
  bluesky: { id: "posts.platform_settings.bluesky", defaultMessage: "Bluesky settings" },
  instagram: { id: "posts.platform_settings.instagram", defaultMessage: "Instagram settings" },
  facebook: { id: "posts.platform_settings.facebook", defaultMessage: "Facebook settings" },
  pinterest: { id: "posts.platform_settings.pinterest", defaultMessage: "Pinterest settings" },
  snapchat: { id: "posts.platform_settings.snapchat", defaultMessage: "Snapchat settings" },
  google_business: { id: "posts.platform_settings.google_business", defaultMessage: "Google Business Profile settings" },
  mastodon: { id: "posts.platform_settings.mastodon", defaultMessage: "Mastodon settings" },
  telegram: { id: "posts.platform_settings.telegram", defaultMessage: "Telegram settings" },
  discord: { id: "posts.platform_settings.discord", defaultMessage: "Discord settings" },
  youtube: { id: "posts.platform_settings.youtube", defaultMessage: "YouTube settings" },
  tiktok: { id: "posts.platform_settings.tiktok", defaultMessage: "TikTok settings" },
  generic: { id: "posts.platform_settings.generic", defaultMessage: "Publishing settings" },
} satisfies Record<string, MessageDescriptor>
