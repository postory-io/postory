/**
 * TypeScript types for sessions matching backend Pydantic schemas
 */

import type { components } from "./api.generated";
import type { DropdownOption, ModelOption } from "./reference";
import type { StudioSource, StudioSurface } from "./studio";
import type { SkillUsedRef } from "./skill";
import type { SentPost } from "./attachedPost";
import type { PublishTaskStatus } from "@/services/publish-tasks";
import type { PostMediaResponse } from "@/services/media";
import type { ConnectorResponse } from "./connector";
import type { NextPart, ScheduledPost } from "./scheduled-post";

/**
 * Message type for chat messages
 * - 'user': Message from the user
 * - 'agent': Natural text response from agent
 * - 'post': Generated post from AI (JSON parsed)
 * - 'thought': Model's internal reasoning/thinking
 * - 'tool_call': Tool/function call by agent
 */
export type MessageType =
  | "user"
  | "agent"
  | "post"
  | "thought"
  | "tool_call"
  | "error";

/**
 * Chat message in the conversation
 */
export interface ChatMessage {
  /** Set on a message no turn wrote (an image drawn on a chat's post outside one): never "the newest reply". */
  id?: string;
  type: MessageType;
  content: string;
  timestamp: string;
  generatedPost?: GeneratedSessionPost;
  toolName?: string;
  /** Set on a `tool_call` whose response was a refusal — the chip says it failed. */
  toolFailed?: boolean;
  /** The refusal's code (`no_case`, `letters_exhausted`…), set with `toolFailed`. */
  toolError?: string;
  /** Set on a `tool_call` that brought outside content in (a search, a link, a connector): its chip opens
   * to it (`services/sessionToolSources.getToolSource`, the chat's owner only). */
  sourceCallId?: string;
  /** Set beside `sourceCallId` when the connector draws a card of its own of the answer (`getToolWidget`). */
  hasWidget?: boolean;
  /** A custom connector call's saved connection name: its chip reads "Used DeepWiki". */
  connectorName?: string;
  /** Sources this specific answer grounded on (renders a "Sources" pill). */
  kbSources?: KbSourceRef[];
  /** The user's own account data this reply read (the quiet "Your account data" chip). */
  accountSources?: AccountSourceRef[];
  /** What this reply's Studio actions did: receipt lines, the Plan tab, a refusal's fix. */
  cards?: ActionCard[];
  /** A user message's photos, numbered for the chat (`Photo 2`); a deleted one leaves the list. */
  attachments?: ChatPhoto[];
  /** A user message's documents: what it read of each opens under the bubble. */
  documents?: ChatDocument[];
  /** The saved posts a user message brought, each with its board card. */
  attachedPosts?: SentPost[];
  /** The id the page gave this turn on send: its optimistic bubble is swapped by it, never by text. */
  clientTurnId?: string;
  /** A user message an image turn sent (the dialog, a card's Generate or Regenerate): an image
   * request, not typed words — its generation and input photos (its card's, once it is there). */
  imageRequest?: ImageRequest;
  /** The skills this reply applied (the "Skill: Hook first" chip). */
  skillsUsed?: SkillUsedRef[];
  /** The elements a user message named by `@slug`, as they were then: their `@slug`s show in colour, a renamed or deleted one's too. */
  elementsUsed?: Array<{ id: string; slug: string; name: string }>;
  /** A user message that shared a page or selection from Chrome: its source, shown under the words. */
  capture?: SharedSource;
}

/** A page or a selection shared from Chrome, or the user's own post a Create image / Create video in
 * the post editor is for (`post`: `url` ""); `text` is "" for a page. */
export interface SharedSource {
  kind: "page" | "selection" | "post";
  url: string;
  title: string;
  text: string;
}

/** What an image turn's user message asked for (`ChatMessage.imageRequest`). */
export interface ImageRequest {
  generationId: string | null;
  references: ImageCardReference[];
}

/** A photo in the chat: `n` is its chat number (none yet on a bubble still sending); expired = past 30 days, no file. */
export interface ChatPhoto {
  video?: boolean
  /** An MP3/WAV audio (a video's audio): its tile plays it, nothing to open. */
  audio?: boolean
  /** A clip's or an audio's length, when the server knows it. */
  seconds?: number | null
  id: string;
  n?: number;
  url: string | null;
  width?: number | null;
  height?: number | null;
  expired?: boolean;
  /** The element that brought it (`@slug` in the words); the user did not attach it. */
  element?: { slug: string; name: string };
  /** An item's picture shown while its turn goes out, before it is a chat photo: nothing to open. */
  preview?: boolean;
  /** A document, not a photo: it rides with the photos to the send, which sends it as `document_ids`. */
  document?: { name: string; pages?: number | null; chars?: number | null };
}

/** A document in a user message: `n` its chat number (none on a bubble still sending); expired = its text is gone. */
export interface ChatDocument {
  id: string;
  n?: number;
  name: string;
  /** A PDF's page count; none for a DOCX or a text file. */
  pages?: number | null;
  chars?: number | null;
  expired?: boolean;
}

/** One thing a Studio action did, under the reply that did it (`ChatMessage.cards`):
 * `receipt` — `action` (draft_saved, scheduled, queued, moved, cancelled, archived,
 * deleted) happened to `postId`; `plan` — the user asked to see their calendar or
 * free slots: the work panel's Plan tab opens at `rangeFrom`; `failure` — `code`
 * refused it, a pace refusal with `nextAllowedAt` (with `action: "publish_now"`: a
 * refused publish); `publish_offer` — only in chats from before 12-23: the confirmation
 * a publish asked for then (`preview`, `credits`), now a closed record;
 * `publish_status` — the deliveries of a post published now, polled to Published by `taskIds`; `image_offer` — an image the
 * reply offers to make (`prompt`, `references`, `target`, `model`, at most
 * `priceCredits`): its Generate sends an image turn with these (`offerId`), its
 * Options… opens the chat's AI image dialog with them;
 * `reply_offer` — drafts answering a channel's comments (`replies`), sent only by
 * its Send (`intent: "reply_send"` with `offerId` and the checked, edited texts);
 * `reply_status` — that click's replies (`replyDeliveries`), sent ones polled by `taskIds`. */
/** What an image card's click made, read on the session's load (`sessions/image_offers.py`). */
export interface ImageOfferGeneration {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  errorCode: string | null;
  creditsCharged: number;
  /** The stored image, when `succeeded`. */
  imageUrl: string | null;
}

/** Why an image card's image stayed in the chat (`ActionCard.reasonCode`). */
export type ImagePlacementReason = NonNullable<components["schemas"]["ActionCard"]["reason_code"]>;

/** One input photo an image card's request used: a chat photo (with its number) or a post's image. */
export interface ImageCardReference {
  kind: "chat_photo" | "post_media";
  id: string;
  n?: number | null;
  url: string | null;
  /** "example": a photo the image followed for its style and format, not changed; absent: a base. */
  role?: "example" | null;
}

export interface ActionCard {
  kind:
    | "receipt" | "plan" | "failure" | "publish_offer" | "publish_status" | "image_offer" | "image"
    | "reply_offer" | "reply_status" | "settings_change" | "setup_change" | "connector_approval" | "media_saved" | "video_offer" | "video";
  action: string | null;
  code: string | null;
  postId: string | null;
  sessionPostId: string | null;
  scheduledPostIds: string[];
  connectionIds: string[];
  at: string | null;
  nextAllowedAt: string | null;
  focus: "calendar" | "slots" | null;
  rangeFrom: string | null;
  rangeTo: string | null;
  issues: string[];
  /** `failure`: the account must be reconnected first — the line links to Channels. */
  reconnect?: boolean;
  /** `receipt`: where the acted-on post stands now — the chat shows it as a compact post card. */
  status?: "draft" | "scheduled" | "archived" | null;
  /** `publish_offer` / `publish_status` of an old chat: the offer the card is, or the click spent;
   * `image_offer`: its id, the idempotency key of its one click. */
  offerId?: string | null;
  preview?: string | null;
  /** `publish_offer`: each version when the accounts get different ones — its accounts, full parts and media. */
  previews?: PublishPreview[];
  credits?: number | null;
  expiresAt?: string | null;
  /** `publish_status`: what `GET /api/publish-tasks/status` polls. */
  taskIds?: string[];
  prompt: string | null;
  /** `image`: the exact text the image model got for this image beyond Postory's fixed template — the
   * prompt plus the skills and post words sent with it; none on an older card: `prompt`. */
  sentPrompt?: string | null;
  /** `image`: the user's own prompt, sent as they wrote it. */
  verbatim?: boolean | null;
  /** `image_offer`: the model its one click generates with, and the most that charges. */
  model?: string | null;
  priceCredits?: number | null;
  /** `image_offer`, read on load: what its click made (absent: not pressed yet);
   * `image`: the generation the image turn ran. */
  generation?: ImageOfferGeneration | null;
  /** `image` (an image turn's result): the chat photo it became and its number. */
  chatPhotoId?: string | null;
  photoN?: number | null;
  /** `image`, `image_offer`: the shape asked for ("match" = like the first photo). */
  aspect?: string | null;
  /** `image`, `image_offer`: the resolution tier drawn ("1K" | "2K" | "4K"; none on an older card: the model's default). */
  resolution?: string | null;
  /** `image` refused `credit_limit`: the cheaper tier of its model the balance covered, and its price (none: none fits). */
  affordableResolution?: string | null;
  affordablePriceCredits?: number | null;
  /** `image` refused `rate_limited`: when the hour's limit lets the next one start. */
  retryAt?: string | null;
  /** `image`, `image_offer`: the input photos, in order. */
  references?: ImageCardReference[];
  /** `image_offer`, and an `image` its turn could not start: where its image goes (none on an older offer: its `sessionPostId`). */
  target?: { kind: "post"; sessionPostId: string } | { kind: "chat" } | null;
  /** `image_offer` for a post, and an `image` its turn could not start: the post's media the new image takes the place of. */
  replaceMediaId?: string | null;
  /** `image_offer` with `replaceMediaId`: which of the post's images that is (1-based, of `count`). */
  replacePlace?: { index: number; count: number } | null;
  /** `image`, read on load: the board post it is on now (its number now) and the media it is there; null = on no post.
   *  `part`: the thread part it is on (1-based); null on a single post. */
  placed?: { sessionPostId: string; number: number | null; mediaId: string | null; replacedMediaId: string | null; part?: number | null } | null;
  /** `image`, read on load: every place it is on now (`placed` the first of them), and the board posts another
   *  version of it stands on and it does not, where Replace puts it (`mediaId`: the version there). */
  placedOn?: ImagePlacement[];
  replacesOn?: ImagePlacement[];
  /** `image`, read on load: the chat photo it redraws or changes, and every chat photo that is a version of it (its own too). */
  versionOf?: string | null;
  versions?: string[];
  /** `image`: drawn by the Create character skill — the card offers Save as character (a Character element). */
  saveAs?: "character" | "location" | null;
  /** `image`, read on load: the user's element its photo is a file of — the card offers Edit element, not Add. */
  element?: { id: string; slug: string; name: string } | null;
  /** `image`, read on load: on no post now, because a newer image took its place on this one. */
  replacedOn?: { sessionPostId: string; number: number | null } | null;
  /** `image`: why its turn left it in the chat (what the turn did; `placed` says where it is now). */
  reasonCode?: ImagePlacementReason | null;
  /** `image`, a carousel's slide: the deck it belongs to, its place (1-based) and the board post it is drawn for.
   *  A deck refused before any slide was drawn has no `slide` and carries `slides`, how many it was to draw. */
  carouselId?: string | null;
  slide?: number | null;
  carouselPostId?: string | null;
  slides?: number | null;
  /** A slide as it stands on that post now (read on load): its image there — its own or a redo's — and its place among the post's media. */
  slideNow?: { mediaId: string; position: number | null; chatPhotoId: string | null; photoN: number | null; imageUrl: string | null } | null;
  /** `receipt`: where its deliveries stand now when that changed since (read on load); a Cancel only while still queued. */
  current?: "cancelled" | "moved" | "scheduled" | "publishing" | "published" | "failed" | null;
  currentAt?: string | null;
  /** `receipt`, read on load: its deliveries still at the time it gave them — what its Cancel takes back. */
  standingIds?: string[];
  /** `receipt`, read on load: each still-queued account's time now. */
  currentTimes?: DeliveryTime[];
  /** Settled while some of its accounts moved to another action: the accounts it still reports on. */
  currentConnectionIds?: string[];
  /** `receipt`, read on load while some accounts still stand: the others' outcome ("Cancelled on X"). */
  settledAccounts?: DeliveryOutcome[];
  /** `reply_offer` / `reply_status`: the channel whose comments these are, and its label ("Bluesky @handle"). */
  connectionId?: string | null;
  platform?: string | null;
  account?: string | null;
  /** `reply_offer`: the network's limit on one reply, what one reply costs, and the drafts. */
  maxChars?: number | null;
  creditsPerReply?: number | null;
  /** `reply_offer` the balance is short of: the card offers Buy credits. */
  needsCredit?: boolean;
  /** `reply_offer` short of credit: how many replies the balance pays for — the card ticks only the first `covers`. */
  covers?: number | null;
  /** `reply_offer` the user cancelled: one muted line. */
  dismissed?: boolean;
  replies?: ReplyOfferItem[];
  /** `reply_status`: each reply the click sent or queued. */
  replyDeliveries?: ReplyDelivery[];
  /** `settings_change`: the setting a typed ask changed, from what, and whether its Undo ran. */
  setting?: SettingChange | null;
  /** `setup_change`: what a turn changed in a board post's accounts, text versions or settings. */
  setupChanges?: SetupChangeRow[];
  /** Where that change lands: the work panel opens this card on this account's tab at the turn's end. */
  cardFocus?: CardFocus | null;
  /** `setup_change`: its own Undo ran, and what of it did not come back. */
  undone?: boolean;
  undoNote?: string | null;
  /** `connector_approval`: the write the agent asked a connector for, run only on its Approve. */
  connectorCall?: ConnectorCall | null;
  /** `media_saved`: files this reply saved to the user's Media from a connector. */
  savedFiles?: SavedMediaFile[];
  /** `video_offer` / `video`: the clip — what one click makes, and once made, the chat's "Video N". */
  video?: ChatVideoCard | null;
}

/** A file a `media_saved` card shows: an audio plays in the chat, an image shows small. */
export interface SavedMediaFile {
  /** Its library file; null for a video's still that is only the chat's. */
  assetId: string | null;
  /** The connector voice it was spoken in: its voice Element says which. */
  voice?: { connector: string; voice_id: string } | null;
  name: string;
  mediaType: string;
  durationSeconds: number | null;
  url: string | null;
  /** A file that is also a chat photo (a video's saved frame): the chat's "Photo N". */
  chatPhotoId?: string | null;
  photoN?: number | null;
  /** An audio's number in the chat: "Audio N", what the words name it by. */
  audioN?: number | null;
  width?: number | null;
  height?: number | null;
  /** An image that is the reply itself (a picture put on a background, a video's still): shown at its own shape, not as a row. */
  large?: boolean;
}

/** A video card's start or end photo: a chat photo (`n` its number), a post's media or a library file. */
export interface ChatVideoFrame {
  kind: "chat_photo" | "post_media" | "library";
  id: string;
  n: number | null;
  url: string | null;
}

/** An element whose files a video takes: `photos` / `videos` are 1-based places in its reference photos / videos. */
export interface ChatVideoElement {
  slug: string;
  name: string;
  category: string;
  photos: number[];
  videos: number[];
  /** A voice's sample among `referenceAudios`, 1-based; absent when it brings none. */
  audios?: number[];
}

/** An element's files a video leaves out: `count` of a `kind` (`audio`: a voice's sample), and why. */
export interface ChatVideoLeftOut {
  slug: string;
  name: string;
  kind: "photo" | "video" | "audio";
  count: number;
  reason: "frame" | "model" | "limit" | "unread";
}

/** What a video offer's click made, or a `video` card's own generation (read on the session's GET). */
export interface ChatVideoGeneration {
  id: string;
  status: "queued" | "running" | "finalizing" | "succeeded" | "failed";
  errorCode: string | null;
  priceCredits: number;
  creditsCharged: number;
  /** When it was asked for (ISO): the progress timer counts from it; null on a refused start or an older card. */
  createdAt?: string | null;
  /** About how long it takes from `createdAt` to done, in seconds (fitted to our runs): the progress bar's length. */
  expectedSeconds?: number | null;
  /** A start the hourly limit refused: when the next one can start (ISO). */
  retryAt?: string | null;
  /** The model it is made with, when the start's answer said (a press with other settings: never the card's first). */
  model?: string | null;
}

/** A `video_offer` / `video` card's clip (`VideoCard`): its inputs and price; once made, its file and where it is. */
export interface ChatVideoCard {
  prompt: string;
  model: string;
  aspect: string;
  durationS: number;
  resolution: string;
  sound: boolean;
  startFrame: ChatVideoFrame | null;
  endFrame: ChatVideoFrame | null;
  /** The library clips a Seedance video follows (its reference videos), resent by the card's start. */
  /** An edit's parts carry the seconds kept (`start`, `end`; none: its start / its end). */
  /** `url`: where it plays now, null once the file is gone. */
  referenceVideos: { kind: string; id: string; seconds: number | null; url?: string | null; n?: number | null; start?: number | null; end?: number | null; width?: number | null; height?: number | null }[];
  /** Photos of what appears in it (a logo, a product; Seedance), never its frames; resent by the start. */
  referencePhotos: ChatVideoFrame[];
  /** The audio it moves to (a beat, a voice; Seedance), with its length and file name; resent by the start. */
  referenceAudios?: { kind: string; id: string; seconds: number | null; name: string | null; url?: string | null; n?: number | null }[];
  /** The chat video ("Video N") this clip continues from its end, one video in parts; its start resends it. */
  continueVideo?: { kind: string; id: string; n: number | null; url?: string | null } | null;
  /** Who is who among its reference photos, videos and audio: the user's elements the words or skills named. */
  elementMap?: ChatVideoElement[];
  /** The elements' files it leaves out, and why (beside a frame, a model that takes none, past its limit). */
  leftOut?: ChatVideoLeftOut[];
  /** Where it goes: the chat, or a post (`postId` its draft, `sessionPostId` its board card). */
  target: "chat" | "post";
  postId: string | null;
  sessionPostId: string | null;
  /** A post target's video the new one takes the place of (a post video's Edit): its Generate sends it. */
  replaceMediaId?: string | null;
  /** The most one click charges. */
  priceCredits: number;
  /** A part of a video in parts: its title and which part of how many; a made part offers the next. */
  series?: { title: string; part: number; of: number } | null;
  /**
   * A costly model's offer, checked before it starts (Seedance 2.x): `sentPrompt` is the prompt the
   * model gets, written at the ask; its Generate sends it (or the user's edit) as it is, with `skillIds`.
   */
  confirm?: boolean;
  sentPrompt?: string | null;
  skillIds?: string[];
  generation: ChatVideoGeneration | null;
  /** Made: the chat file it became ("Video N") and that file; `url` null once deleted. */
  chatAttachmentId: string | null;
  videoN: number | null;
  url: string | null;
  posterUrl: string | null;
  durationSeconds: number | null;
  width: number | null;
  height: number | null;
  /** A post target's outcome, and every board post holding it now. */
  placed: boolean | null;
  placeReason: string | null;
  placedOn: ImagePlacement[];
}

/** A `connector_approval` card's call: where, which tool, the exact arguments it runs with, and where it stands. */
export interface ConnectorCall {
  connectionId: string;
  connector: string;
  providerSlug: string | null;
  tool: string;
  args: Record<string, unknown>;
  destructive: boolean;
  /** "Always allow" is offered (never for a destructive tool). */
  canAlways: boolean;
  /** pending · approved · executing · done · denied · expired · stale · failed */
  status: string;
}

/** A `connector_approval` card's button (`SendMessageRequest.connectorDecision`). */
export type ConnectorDecision = "approve" | "deny" | "approve_always";

/** One account's change on a `setup_change` card. */
export interface SetupChangeRow {
  connectionId: string;
  change: "added" | "removed" | "own_text" | "shared_text" | "settings";
  /** `settings`: the network settings set or cleared. */
  keys: string[];
  /** `removed`: the time of the queued delivery it cancelled. */
  cancelledAt: string | null;
}

/** A board card to bring into view, the account tab to open and the panel (its settings strip, its text, its accounts). */
export interface CardFocus {
  postId: string;
  accountId: string | null;
  panel: "settings" | "text" | "accounts";
}

/** A saved skill as a `settings_change` card shows it. */
export interface SettingSkill {
  id: string | null;
  slug: string;
  name: string;
  description: string;
  instructions: string;
  kind?: string | null;
  autoApply?: boolean | null;
  always?: boolean | null;
  enabled?: boolean | null;
  /** Its cover's library file; null: none of its own. */
  coverAssetId: string | null;
}

/** An element as a `settings_change` card shows it. */
export interface SettingElement {
  id: string | null;
  slug: string;
  name: string;
  /** null on a card saved before categories. */
  category: string | null;
  text: string;
  assetIds: string[];
}

/** What a typed ask changed in the user's settings: AI instructions (a section's text before → after; an
 * account's bio, writing profile and posting language too), writing in their style on an account (on/off), a
 * skill or element (before → after; none before = new, none after = deleted), or an account's posting times (said plainly). */
export interface SettingChange {
  what: "instructions" | "voice" | "skill" | "element" | "posting_times" | "media";
  /** `media`: which library change. */
  mediaOp: "folder_made" | "folder_renamed" | "folder_deleted" | "files" | "settings" | "photos_saved" | null;
  /** `media`: the folder or files it names. */
  name: string | null;
  /** False: the change has no Undo (a folder deleted, photos saved, files only ordered). */
  undoable: boolean | null;
  section: "writer" | "assistant" | "account" | "bio" | "writing_profile" | "posting_language" | null;
  connectionId: string | null;
  account: string | null;
  beforeText: string | null;
  afterText: string | null;
  beforeOn: boolean | null;
  afterOn: boolean | null;
  skillBefore: SettingSkill | null;
  skillAfter: SettingSkill | null;
  elementBefore: SettingElement | null;
  elementAfter: SettingElement | null;
  undone: boolean;
}

/** One comment of a `reply_offer` card and the reply drafted for it. */
export interface ReplyOfferItem {
  /** The comment's id on the network: what a Send names. */
  replyTo: string;
  author: string;
  authorName: string | null;
  comment: string;
  /** The post the comment is under: comments under one post are grouped. */
  parentId: string | null;
  parentPreview: string | null;
  draft: string;
  /** Answered elsewhere since: no Send for it. */
  answered: boolean;
  /** Why this reply cannot go as it is (a code), or null. */
  issue: string | null;
}

/** One reply a `reply_status` card reports. */
export interface ReplyDelivery {
  replyTo: string;
  /** The reply's post. */
  postId: string | null;
  /** Its delivery (`scheduled_posts` row), set while queued: what its Cancel takes back. */
  scheduledPostId: string | null;
  status: "publishing" | "published" | "queued" | "failed";
  at: string | null;
  /** The reply on the network, once known. */
  url: string | null;
  code: string | null;
}

/** One account of a receipt that settled while others are still queued. */
export interface DeliveryOutcome {
  connectionId: string;
  status: "cancelled" | "publishing" | "published" | "failed";
}

/** One version a Studio publish now sends: the accounts that get it and its full parts (`ActionCard.previews`). */
export interface PublishPreview {
  connectionIds: string[];
  /** "X @alice, Bluesky @alice": network names and handles, no copy. */
  label: string;
  parts: { text: string; kind: "finisher" | "comment" | null; media: { id: string; url: string | null; mimeType: string | null }[] }[];
}

/** One account's queued delivery time, read from the calendar. */
export interface DeliveryTime {
  connectionId: string;
  at: string;
}

/** What account data a Studio reply read — never the data (`ChatMessage.account_sources`). */
export interface AccountSourceRef {
  accountId: string;
  platform: string | null;
  username: string | null;
  kind: "performance" | "top_posts" | "received_replies";
  /** Days back the read covered. */
  days: number;
  /** The local days (YYYY-MM-DD) of a named span; omitted for a read of days back. */
  since?: string;
  until?: string;
  /** Items read (posts, replies); omitted for the numbers. */
  count?: number;
  /** When the channel's data it read was last refreshed (ISO); omitted when unknown. */
  refreshedAt?: string;
}

export interface GeneratedSessionPost {
  post: string;
}

/** Copy that the user saw and confirmed before Studio refetches for direct Post. */
export interface SessionPostPublishSnapshot {
  text: string;
  parts: string[] | null;
}

/**
 * Post stored in session state (X/Twitter style post)
 */
export interface SessionPost {
  id: string;
  post: string;
  /** Full ordered list of thread parts when this is a thread, else null. */
  parts: string[] | null;
  /** Canonical wait after the previous part; root is null. Absent in older responses. */
  partDelays?: (number | null)[] | null;
  isThread: boolean;
  createdAt: string;
  updatedAt: string;
  archivedAt: string | null;
  parentId: string | null;
  model: string | null;
  dbPostId: string | null;
  /** Studio: the draft this board post was saved as — its parts and media live there from then on. */
  savedDraftId?: string | null;
  /** The user took every account off the card: it is for none, not the chat's account. */
  accountsCleared?: boolean;
  topicTag: string | null;
  communityId: string | null;
  shareWithFollowers: boolean;
  isGhost: boolean;
  socialConnectionId: string | null;
  contentPlatform?: string | null;
  // `target`: an extra account the Studio chat wrote this post for (its own version
  // in `partsOverride` when adapted); the save carries it, so the composer selects it.
  // `postType`: the account's stored post type (an Instagram Reel): the card's media and video caps read it.
  perConnectionSettings?: Record<string, { contentOverride?: string | null; partsOverride?: string[] | null; topicTag?: string | null; communityId?: string | null; shareWithFollowers?: boolean; isGhost?: boolean; target?: boolean; postType?: string; networkSettings?: Record<string, unknown> }>;
  /** Studio: where the draft this post was saved as stands — the card's status line. Published: no Queue any more. */
  placement?: SessionPostPlacement | null;
  /** Bumped when chat photos go onto the card (the agent, or "Add to post"): the card re-reads its media. */
  mediaRev?: number;
  /** A non-owner read only: the owner's media on this card's post, read by the session GET — the
   * card shows it and never calls the owner-only media and post reads. */
  readOnlyMedia?: ReadOnlyPostMedia;
  /** A non-owner read only: the owner's delivery rows of this card's post — the card shows them and
   * never calls the owner-only scheduled-posts read. */
  readOnlyDeliveries?: ScheduledPost[];
}

/** A board card's media as its owner's card reads it, for a read-only view of another user's chat. */
export interface ReadOnlyPostMedia {
  /** As `GET /api/posts/{id}/media` gives it. */
  media: PostMediaResponse[];
  /** The thread's parts as `GET /api/posts/{id}` gives them; null: none were read. */
  parts: { segmentId?: string; content: string; media: PostMediaResponse[]; delaySeconds?: number | null }[] | null;
}

export interface SessionPostPlacement {
  state: "draft_saved" | "queued" | "scheduled" | "publishing" | "published" | "failed";
  at: string | null;
  connectionIds: string[];
  postId: string | null;
  /** The post that went out, once a part of it is live: what the card's Open opens. Never the chat's own copy. */
  publishedPostId?: string | null;
  /** Queued: each account's own time (accounts moved apart differ). */
  times?: DeliveryTime[];
  /** Failed: a thread that went out only in part — no Queue (it would repeat the live parts), only the Retry that resumes it. */
  partial?: boolean;
  /** Each account the card already went out to, is going out to or reached only in part: its version tab reads that, never a Queue. */
  sent?: Record<string, "publishing" | "published" | "partial">;
  /** Each account whose thread is part-way out, its next part waiting for its delay, or whose live post waits for its added comment. */
  waiting?: Record<string, NextPart>;
  /** Each account whose delivery still waits and can be stopped, and the post it hangs on (`getWaitingDeliveries`). */
  stoppable?: Record<string, string>;
  /** The post's Publish now deliveries, the newest of each account (`PlacementPublish`). */
  publishes?: { taskId: string; connectionId: string; at: string }[];
  /** Published, then every copy deleted from its platform by Postory ("Delete from X"): the card says so. */
  deleted?: boolean;
}

export interface KbSourceRef {
  sourceId: string;
  title: string;
  url: string | null;
  tags: string[];
}

export interface SessionDetail {
  id: string;
  createdAt: string;
  /** The chat's stored name; null for an untitled chat. Optional only so hand-built fixtures keep compiling. */
  title?: string | null;
  messages: ChatMessage[];
  latestPost: GeneratedSessionPost | null;
  posts: SessionPost[];
  archivedPosts: SessionPost[];
  /** The one post selected; null with none or several (`selectedPostIds`). */
  selectedPostId: string | null;
  /** Every ticked post on the board, in board order; read through `boardSelection`.
   * Optional only so hand-built fixtures keep compiling; the transforms always set it. */
  selectedPostIds?: string[];
  parsedContent: string | null;
  webSearchResult: string | null;
  webSearchSources: string[] | null;
  kbSources: KbSourceRef[] | null;
  /** The archive the latest reply offers (its posts, "Archive N posts" and Cancel), or null.
   * Optional only so hand-built fixtures keep compiling; the transforms always set it. */
  archiveOffer?: ArchiveOffer | null;
  mode: DropdownOption | null;
  postType: DropdownOption | null;
  model: ModelOption | null;
  charLimit: number | null;
  languages: DropdownOption[] | null;
  socialConnectionId: string | null;
  /** "Write for": the default accounts new posts go to, the main one (`socialConnectionId`) first. Optional
   * so hand-built fixtures keep compiling; the transforms always set it. */
  socialConnectionIds?: string[];
  /** Every account a post in this chat goes to — each post owns its accounts. */
  postsConnectionIds?: string[];
  socialConnectionPlatform: string | null;
  socialConnectionUsername: string | null;
  socialConnectionAvatarUrl: string | null;
  isOwner: boolean;
  ownerName: string | null;
  ownerAvatarUrl: string | null;
  /** A non-owner read only: where each delivery this chat's publish lines name stands, read as
   * its owner — the lines show these and never poll. Null on the owner's own read. */
  publishOutcomes?: PublishTaskStatus[] | null;
  /** A non-owner read only: the owner's accounts this chat and its board name, display fields only,
   * read as its owner — the cards name their accounts by these, never the viewer's. Null on
   * the owner's own read. */
  boardConnectors?: ConnectorResponse[] | null;
  /** A non-owner read only: the owner's library files the board names as a YouTube cover, read as
   * its owner — the cards show these instead of their owner-only library read. Null on the owner's own read. */
  boardCovers?: { id: string; url: string; file_name: string }[] | null;
  /** First message that never ran (empty transcript only). */
  unsentMessage: string | null;
  /**
   * Why it never ran, when known: "plan_limit" — the credit / case gate refused
   * it. Only then does the page say "out of credits".
   */
  unsentReason?: "plan_limit" | null;
  /** The page or selection shared from Chrome with the unsent first message: the chat's first send carries it. */
  unsentCapture?: SharedSource | null;
  /** The Restore route only: what it did to the publishes the card's Remove cancelled (account ids each). */
  restore?: { rearmed: string[]; passed: string[]; refused: string[] } | null;
  studioSource: StudioSource | null;
  surface: StudioSurface;
  /** An AI app started this chat (MCP generate_post): "mcp" | "api"; else null. */
  createdVia?: string | null;
  /** The chat's agent takes connectors (`connectors_available`: a Home chat, a card's after its first turn). */
  toolConnectorsAvailable?: boolean;
  /** The number the chat gives the next file it numbers: the composer's new tiles show theirs from it. */
  nextAttachmentN?: number | null;
}

export interface CreateSessionOptions {
  message: string;
  mode?: DropdownOption;
  postType?: DropdownOption;
  charLimit?: number;
  model?: ModelOption;
  languages?: DropdownOption[];
  socialConnectionId?: string;
  /** The chat's accounts, the main one first (wins over `socialConnectionId`). */
  socialConnectionIds?: string[];
  sourcePostId?: string;
  timezone?: string;
  studioSource?: StudioSource;
  /** Which chat product this session belongs to. Fixed at creation. */
  surface?: StudioSurface;
  /** The user's skills (their chips) for the chat's first turn alone. */
  skillIds?: string[];
  /** A page or selection shared from Chrome: the first turn's source. */
  capture?: SharedSource;
}

/**
 * Config fields here are tri-state and the backend reads them that way
 * (`model_fields_set` in `send_message_route`): `undefined` omits the key and
 * leaves the session's current value alone, `null` (or `[]` for `languages`)
 * is sent explicitly and clears it. Sending `undefined` for a cleared value —
 * which is what the composer used to do — is how the drawer's Clear buttons
 * ended up as no-ops: the pill disappeared, the agent kept the old value.
 */
/** What a button asked a turn for (`SendMessageRequest.intent` on the server):
 * `recreate` is Studio's Recreate button (replace the selected post, or the board);
 * `archive_posts` is the archive offer's "Archive N posts", archiving the posts of the
 * offer `offerId` names;
 * `translate` is the Translate quick action, one copy per `translateLanguages` entry;
 * `queue_post` / `offer_publish` / `save_post` are the post card's placing button for the
 * one board post in `postIds` (`offer_publish` publishes it: its dialog was confirmed); `reply_send` is a
 * reply card's Send (its `offerId` and the checked `replies`) — the only way a turn
 * answers comments. */
export type TurnIntent =
  | "recreate" | "archive_posts" | "translate"
  | "queue_post" | "offer_publish" | "save_post" | "generate_image" | "reply_send"
  /** A post card's Format: fix and format the post in `postIds` in place. */
  | "format_post"
  /** A connector approval card's button: its `offerId` and `connectorDecision`. */
  | "connector_approval"
  /** The composer's Generate video: the message is written and its one video started, no agent turn. */
  | "generate_video";

/** One reply a `reply_send` click sends: the comment it answers and the text as the card left it. */
export interface ReplySendItem {
  replyTo: string;
  text: string;
}

/** A place an image card names: a board post (its number now), the media there, a thread's part (1-based). */
export interface ImagePlacement {
  sessionPostId: string;
  number: number | null;
  mediaId: string | null;
  part?: number | null;
}

/** Where an image turn's image goes: a board post (by its session post id), or the chat alone. */
export type ImageTurnTarget = { kind: "post"; postId: string } | { kind: "chat" };

/**
 * An image turn's request (`SendMessageRequest.image`, contract S2 of
 * chat-image-generation-execution.md): what to draw, with which model and shape,
 * from which photos, and where it goes — frozen at the click. `replaceMediaId`
 * (a post target only): the media on that post the new image takes the place of.
 */
export interface ImageTurnRequest {
  prompt: string;
  model: string;
  /** "1:1" | "4:5" | "16:9" | "match". */
  aspect: string;
  /** One of the model's tiers; absent: its default. */
  resolution?: string | null;
  /** Bases first; an example to follow (not changed) has `role: "example"`. */
  references: { kind: "chat_photo" | "post_media"; id: string; role?: "example" | null }[];
  target: ImageTurnTarget;
  replaceMediaId?: string | null;
  /** The chat photo it is a new version of (a result's Regenerate). */
  versionOf?: string | null;
  /** A post target, no replace: the media the new image goes right before (a failed carousel slide's Try again). */
  beforeMediaId?: string | null;
  /** The carousel slide's generation this redraws: the new image is that slide (its alt its words). */
  slideOf?: string | null;
  /** One per press of Generate; a retry of the same press reuses it. */
  idempotencyKey: string;
  /** The chat card offer this press spends (S3). */
  offerId?: string | null;
  /** Where it was asked from (analytics only). */
  source?: NonNullable<components["schemas"]["ImageTurnRequest"]["source"]> | null;
}

/** A video turn's start or end photo: a chat photo (this message's too), a post's media or a library image. */
export interface VideoTurnFrame {
  kind: "chat_photo" | "post_media" | "library";
  id: string;
}

/**
 * A video turn's request (`SendMessageRequest.video`, with `intent: "generate_video"`):
 * the message's words are the prompt (`/slug`, `@slug` as typed), the settings frozen at the click.
 * Frames: `startFrame` / `endFrame` when named; else the message's `attachmentIds` in order — the first
 * the start, the second the end (`frame_not_supported` on a model without one), a third `too_many_frames`.
 * Empty fields take the model's default. Its card ("Video N") sits under the message.
 */
export interface VideoTurnRequest {
  model?: string | null;
  aspect?: string | null;
  durationS?: number | null;
  resolution?: string | null;
  /** Absent: on. Off only on a model whose sound is optional. */
  sound?: boolean | null;
  startFrame?: VideoTurnFrame | null;
  endFrame?: VideoTurnFrame | null;
  /** Absent: the chat. */
  target?: ImageTurnTarget;
  /** A post target's video the new one takes the place of (Regenerate on a post). */
  replaceMediaId?: string | null;
  /** One per press; absent, the message's `clientTurnId` names it (a resend makes one video). */
  idempotencyKey?: string | null;
}

/**
 * The composer's video settings a message carries (`SendMessageRequest.video_defaults`):
 * what a video the user asks for in words is made with (words that name one win).
 */
export interface VideoDefaults {
  model?: string;
  aspect?: string;
  durationS?: number;
  resolution?: string;
  sound?: boolean;
  /** A Seedance reference the clip follows. */
  referenceVideos?: { kind: "library"; id: string }[];
  /** The audio the clip moves to (Seedance). */
  referenceAudios?: { kind: "library"; id: string }[];
  /** A post video's Edit: the board post the new clip goes on, in place of its video `replaceMediaId`. */
  replacePostId?: string;
  replaceMediaId?: string;
  /** Sent from the Create video window: a video is what the message is for. */
  asked?: boolean;
}

/**
 * The composer's image settings a message carries (`SendMessageRequest.image_defaults`,
 * contract S5b): the model, shape and place an image the user asks for in
 * words is drawn with (words that name one win). `target` absent: the server's rule.
 */
export interface ImageDefaults {
  model?: string;
  /** "1:1" | "4:5" | "16:9" | "match". */
  aspect?: string;
  /** The user picked `aspect` (a picked square wins over a skill's shape as any picked one does). */
  aspectPicked?: boolean;
  /** The tier picked: drawn when the model has it, else its default. */
  resolution?: string;
  target?: ImageTurnTarget;
  /** The chat photo this message edits: the one a result's Edit or a post card's Edit with AI put in the composer, still there. */
  editPhotoId?: string;
  /** A post card's Edit with AI (or an edited held slide's redo): the post image the new one takes the place of. */
  replaceMediaId?: string;
  /** An edited held Regenerate: the chat photo its card's turn is a new version of. */
  versionOf?: string;
  /** Sent from the Create image window: an image is what the message is for, and it starts on its image's price, not a chat message's. */
  asked?: boolean;
}

/** One post an archive offer names: a board post (`sessionPostId`) or a calendar post (`postId`). */
export interface ArchiveOfferPost {
  sessionPostId: string | null;
  postId: string | null;
  preview: string;
  connectionIds: string[];
  status: string | null;
  at: string | null;
}

/** The archive the last Studio reply offers: every archive asked
 * for in words lists its posts and waits for this card's click. "Archive N posts" sends
 * `intent: "archive_posts"` with `offerId`; Cancel dismisses it (`dismissed`). */
export interface ArchiveOffer {
  offerId: string;
  /** "create": new posts were added alongside these; "manage": nothing was written. */
  kind: "create" | "manage";
  posts: ArchiveOfferPost[];
  dismissed: boolean;
}

/** What a Studio post card's placing button gets from its card: open its schedule
 * (Edit & Schedule: "Pick a time…"), and save its unsaved edits before a button turn. */
export interface SessionPostPlacingActions {
  /** The post is out or going (its placement, or a Publish now this tab still tracks): no Queue. */
  sending: boolean;
  /** Several accounts: the version tab shown — its own standing, and its Queue acts on that account alone once another is placed. */
  accountId?: string | null;
  pickTime: () => void;
  flush: () => Promise<boolean>;
  /** Every reason it can't go out yet, each about one account (none: the post as a whole); they hold Queue and Publish now. */
  issues?: { key: string; message: string; reconnect?: boolean; accountId: string | null }[];
  /** A row clicked: the card goes to its fix. */
  onIssue?: (key: string) => void;
  onReconnect?: (key: string) => void;
}

export interface SendMessageRequest {
  message: string;
  intent?: TurnIntent;
  /** The board post a placing-button turn acts on. */
  postIds?: string[];
  /** The offer an `archive_posts` or `reply_send` click spends. */
  offerId?: string;
  /** With `intent: "reply_send"`: the checked replies, edited text. */
  replies?: ReplySendItem[];
  /** With `intent: "connector_approval"`: the button pressed. */
  connectorDecision?: ConnectorDecision;
  /** The accounts a placing-button turn acts on (the card's version tab); omitted, all the post's. */
  connectionIds?: string[];
  postType?: DropdownOption | null;
  model?: ModelOption;
  /** `model` runs this turn alone; the chat keeps its own model. */
  modelOnce?: boolean;
  /** The message is the quick actions' ready sentences alone: its language is not the user's. */
  readyText?: boolean;
  charLimit?: number | null;
  /** The languages a `translate` turn adds, as the quick action picked them. */
  translateLanguages?: DropdownOption[];
  languages?: DropdownOption[] | null;
  socialConnectionId?: string | null;
  /** The chat's accounts, the main one first; `[]` clears them (tri-state like the rest). */
  socialConnectionIds?: string[];
  timezone?: string;
  /** Confirmed chat photos this turn sends (at most 10); never with an `intent`. */
  attachmentIds?: string[];
  /** Confirmed chat documents this turn sends (at most 5), never in `attachmentIds`; never with an `intent`. */
  documentIds?: string[];
  /** The user's saved posts this turn brings (at most 5); never with an `intent`. */
  draftIds?: string[];
  /** The page's own id for this turn, echoed on its user message. */
  clientTurnId?: string;
  /** With `intent: "generate_image"`: the image a card's press makes (Regenerate, Try again, an offer's Generate). */
  image?: ImageTurnRequest;
  /** With `intent: "generate_video"`: the video this message makes (the composer's Video mode, a video card's Regenerate). */
  video?: VideoTurnRequest;
  /** A message without `image`: the composer's image settings. */
  imageDefaults?: ImageDefaults;
  /** A message without `image` or `video`: the composer's video settings; absent, the remembered ones. */
  videoDefaults?: VideoDefaults;
  /** Client-only: a credit refusal opens the app's limit dialog (an image turn the user is looking at). */
  showLimitDialog?: boolean;
  /** The user's skills (their chips) for this turn alone; `[]` says "none", omitted
   * a new chat's first turn takes those it was created with. */
  skillIds?: string[];
}


/**
 * Request body for inline post editing
 */
export interface UpdateSessionPostRequest {
  post?: string;
  connectionContentOverrides?: Record<string, string | null>;
}

export interface SendMessageTaskResponse {
  taskId: string;
  session: SessionDetail;
}

export interface TaskStatusResponse {
  status: "none" | "processing" | "completed" | "failed";
  taskId: string | null;
  error: string | null;
}
