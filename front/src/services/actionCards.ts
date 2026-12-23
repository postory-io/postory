/**
 * `ChatMessage.cards` from the session payload: what a Studio reply's
 * calendar actions did — receipts, the Plan tab, a refusal's fix, the delete offer,
 * the publish confirmation and its status —
 * the image a turn offers to make (its model and most price), and an image
 * turn's result (`image`: the chat photo, where it went, what it cost), and the
 * replies to a channel's comments a turn offers (`reply_offer`) and sent (`reply_status`).
 * The session transform (`sessions.ts`) maps them here.
 */
import type { components } from "@/types/api.generated";
import type {
  ActionCard, CardFocus, ChatVideoCard, ChatVideoFrame, ChatVideoGeneration, ChatVideoLeftOut, ImageCardReference, ImageOfferGeneration, ImagePlacement, ReplyDelivery, SettingElement, SettingChange, SettingSkill,
  SetupChangeRow,
} from "@/types/session";

interface BackendSettingSkill {
  id?: string | null;
  slug?: string | null;
  name?: string | null;
  description?: string | null;
  instructions?: string | null;
  kind?: string | null;
  auto_apply?: boolean | null;
  always?: boolean | null;
  enabled?: boolean | null;
  cover_asset_id?: string | null;
}

interface BackendSettingElement {
  id?: string | null;
  slug?: string | null;
  name?: string | null;
  category?: string | null;
  text?: string | null;
  asset_ids?: string[] | null;
}

interface CardPlacement {
  session_post_id: string;
  number?: number | null;
  media_id?: string | null;
  part?: number | null;
}

function placement(place: CardPlacement): ImagePlacement {
  return { sessionPostId: place.session_post_id, number: place.number ?? null, mediaId: place.media_id ?? null, part: place.part ?? null };
}

export interface BackendActionCard {
  kind: ActionCard["kind"];
  action?: string | null;
  code?: string | null;
  post_id?: string | null;
  session_post_id?: string | null;
  scheduled_post_ids?: string[] | null;
  connection_ids?: string[] | null;
  at?: string | null;
  next_allowed_at?: string | null;
  focus?: "calendar" | "slots" | null;
  range_from?: string | null;
  range_to?: string | null;
  issues?: string[] | null;
  reconnect?: boolean | null;
  status?: "draft" | "scheduled" | "archived" | null;
  offer_id?: string | null;
  preview?: string | null;
  previews?: {
    connection_ids?: string[] | null;
    label?: string | null;
    parts?: { text?: string | null; kind?: string | null; media?: { id: string; url?: string | null; mime_type?: string | null }[] | null }[] | null;
  }[] | null;
  credits?: number | null;
  expires_at?: string | null;
  task_ids?: string[] | null;
  pace_warnings?: { connection_id: string; code: string; next_allowed_at?: string | null; minutes_ago?: number | null }[] | null;
  prompt?: string | null;
  /** `image`: the exact text sent to the image model beyond the fixed template; none on an older card. */
  sent_prompt?: string | null;
  /** `image`: the user's own prompt, sent as written. */
  verbatim?: boolean | null;
  model?: string | null;
  price_credits?: number | null;
  generation?: {
    id: string;
    status: string;
    error_code?: string | null;
    credits_charged?: number | null;
    image_url?: string | null;
  } | null;
  chat_photo_id?: string | null;
  photo_n?: number | null;
  aspect?: string | null;
  resolution?: string | null;
  affordable_resolution?: string | null;
  affordable_price_credits?: number | null;
  retry_at?: string | null;
  references?: { kind: "chat_photo" | "post_media"; id: string; n?: number | null; url?: string | null; role?: "example" | null }[] | null;
  placed?: { session_post_id: string; number?: number | null; media_id?: string | null; replaced_media_id?: string | null; part?: number | null } | null;
  placed_on?: CardPlacement[] | null;
  replaces_on?: CardPlacement[] | null;
  version_of?: string | null;
  versions?: string[] | null;
  save_as?: "character" | "location" | null;
  element?: { id: string; slug: string; name: string } | null;
  replaced_on?: { session_post_id: string; number?: number | null } | null;
  reason_code?: ActionCard["reasonCode"];
  carousel_id?: string | null;
  slide?: number | null;
  carousel_post_id?: string | null;
  slides?: number | null;
  slide_now?: { media_id: string; position?: number | null; chat_photo_id?: string | null; photo_n?: number | null; image_url?: string | null } | null;
  target?: { kind: "post" | "chat"; session_post_id?: string | null } | null;
  replace_media_id?: string | null;
  replace_place?: { index: number; count: number } | null;
  current?: ActionCard["current"];
  current_at?: string | null;
  standing_ids?: string[] | null;
  current_times?: { connection_id: string; at: string }[] | null;
  current_connection_ids?: string[] | null;
  settled_accounts?: { connection_id: string; status: "cancelled" | "publishing" | "published" | "failed" }[] | null;
  connection_id?: string | null;
  platform?: string | null;
  account?: string | null;
  max_chars?: number | null;
  credits_per_reply?: number | null;
  needs_credit?: boolean | null;
  covers?: number | null;
  dismissed?: boolean | null;
  /** `reply_offer`: the comments and drafts; `reply_status`: each reply's delivery. */
  replies?: {
    reply_to: string;
    author?: string | null;
    author_name?: string | null;
    comment?: string | null;
    parent_id?: string | null;
    parent_preview?: string | null;
    draft?: string | null;
    answered?: boolean | null;
    issue?: string | null;
    post_id?: string | null;
    scheduled_post_id?: string | null;
    status?: string | null;
    at?: string | null;
    url?: string | null;
    code?: string | null;
  }[] | null;
  /** `media_saved`. */
  saved_files?: {
    asset_id: string;
    name: string;
    media_type: string;
    duration_seconds?: number | null;
    url?: string | null;
    /** The connector voice it was spoken in. */
    voice?: { connector: string; voice_id: string } | null;
    chat_photo_id?: string | null;
    photo_n?: number | null;
    audio_n?: number | null;
    width?: number | null;
    height?: number | null;
    large?: boolean;
  }[] | null;
  /** `connector_approval`. */
  connector?: {
    connection_id: string;
    connector: string;
    provider_slug?: string | null;
    tool: string;
    args?: Record<string, unknown> | null;
    destructive?: boolean | null;
    can_always?: boolean | null;
    status?: string | null;
  } | null;
  /** `settings_change`. */
  setting?: {
    what: SettingChange["what"];
    media_op?: SettingChange["mediaOp"];
    name?: string | null;
    undoable?: boolean | null;
    section?: SettingChange["section"];
    connection_id?: string | null;
    account?: string | null;
    before_text?: string | null;
    after_text?: string | null;
    before_on?: boolean | null;
    after_on?: boolean | null;
    skill_before?: BackendSettingSkill | null;
    skill_after?: BackendSettingSkill | null;
    element_before?: BackendSettingElement | null;
    element_after?: BackendSettingElement | null;
    undone?: boolean | null;
  } | null;
  /** `setup_change`. */
  setup_changes?: {
    connection_id: string;
    change: SetupChangeRow["change"];
    keys?: string[] | null;
    cancelled_at?: string | null;
  }[] | null;
  card_focus?: { post_id: string; account_id?: string | null; panel: CardFocus["panel"] } | null;
  undone?: boolean | null;
  undo_note?: string | null;
  /** `video_offer` / `video`: the clip. */
  video?: components["schemas"]["VideoCard"] | null;
}

function settingSkill(raw: BackendSettingSkill | null | undefined): SettingSkill | null {
  return raw ? {
    id: raw.id ?? null, slug: raw.slug ?? "", name: raw.name ?? "", description: raw.description ?? "",
    instructions: raw.instructions ?? "", kind: raw.kind ?? null, autoApply: raw.auto_apply ?? null, always: raw.always ?? null,
    enabled: raw.enabled ?? null, coverAssetId: raw.cover_asset_id ?? null,
  } : null;
}

function settingElement(raw: BackendSettingElement | null | undefined): SettingElement | null {
  return raw ? {
    id: raw.id ?? null, slug: raw.slug ?? "", name: raw.name ?? "", category: raw.category ?? null, text: raw.text ?? "",
    assetIds: raw.asset_ids ?? [],
  } : null;
}

/** A `settings_change` card's setting. */
function settingChange(raw: BackendActionCard["setting"]): SettingChange | null {
  return raw ? {
    what: raw.what,
    mediaOp: raw.media_op ?? null,
    name: raw.name ?? null,
    undoable: raw.undoable ?? null,
    section: raw.section ?? null,
    connectionId: raw.connection_id ?? null,
    account: raw.account ?? null,
    beforeText: raw.before_text ?? null,
    afterText: raw.after_text ?? null,
    beforeOn: raw.before_on ?? null,
    afterOn: raw.after_on ?? null,
    skillBefore: settingSkill(raw.skill_before),
    skillAfter: settingSkill(raw.skill_after),
    elementBefore: settingElement(raw.element_before),
    elementAfter: settingElement(raw.element_after),
    undone: raw.undone === true,
  } : null;
}

const GENERATION_STATUSES: ReadonlySet<string> = new Set(["queued", "running", "succeeded", "failed"]);
const KINDS: ReadonlySet<string> = new Set([
  "receipt", "plan", "failure", "publish_offer", "publish_status", "image_offer", "image", "reply_offer", "reply_status",
  "settings_change", "setup_change", "connector_approval", "media_saved", "video_offer", "video",
]);
const VIDEO_STATUSES: ReadonlySet<string> = new Set(["queued", "running", "finalizing", "succeeded", "failed"]);

function videoFrame(raw: components["schemas"]["VideoCardFrame"] | null | undefined): ChatVideoFrame | null {
  return raw ? { kind: raw.kind, id: raw.id, n: raw.n ?? null, url: raw.url ?? null } : null;
}

/** The card's element fields until the contract is regenerated with them. */
type RawVideoCard = components["schemas"]["VideoCard"];

/** A video card's clip (`VideoCard`), camel-cased. */
export function videoCard(raw: RawVideoCard): ChatVideoCard {
  const generation: ChatVideoGeneration | null = raw.generation && VIDEO_STATUSES.has(raw.generation.status) ? {
    id: raw.generation.id,
    status: raw.generation.status as ChatVideoGeneration["status"],
    errorCode: raw.generation.error_code ?? null,
    priceCredits: raw.generation.price_credits ?? 0,
    creditsCharged: raw.generation.credits_charged ?? 0,
    createdAt: raw.generation.created_at ?? null,
    expectedSeconds: raw.generation.expected_seconds ?? null,
    retryAt: raw.generation.retry_at ?? null,
  } : null;
  return {
    prompt: raw.prompt ?? "",
    model: raw.model,
    aspect: raw.aspect,
    durationS: raw.duration_s,
    resolution: raw.resolution,
    sound: raw.sound ?? true,
    startFrame: videoFrame(raw.start_frame),
    endFrame: videoFrame(raw.end_frame),
    referenceVideos: (raw.reference_videos ?? []).map((r) => ({ kind: r.kind, id: r.id, seconds: r.seconds ?? null, n: r.n ?? null, start: r.start ?? null, end: r.end ?? null, width: r.width ?? null, height: r.height ?? null })),
    referencePhotos: (raw.reference_photos ?? []).flatMap((r) => videoFrame(r) ?? []),
    referenceAudios: (raw.reference_audios ?? []).map((r) => ({ kind: r.kind, id: r.id, seconds: r.seconds ?? null, name: r.name ?? null, n: r.n ?? null })),
    continueVideo: raw.continue_video ? { kind: raw.continue_video.kind, id: raw.continue_video.id, n: raw.continue_video.n ?? null } : null,
    elementMap: (raw.element_map ?? []).map((e) => ({ slug: e.slug, name: e.name, category: e.category, photos: e.photos ?? [], videos: e.videos ?? [], ...(e.audios?.length ? { audios: e.audios } : {}) })),
    leftOut: (raw.left_out ?? []).map((l) => ({ slug: l.slug, name: l.name, kind: l.kind as ChatVideoLeftOut["kind"], count: l.count ?? 1, reason: l.reason as ChatVideoLeftOut["reason"] })),
    target: raw.target === "post" ? "post" : "chat",
    postId: raw.post_id ?? null,
    sessionPostId: raw.session_post_id ?? null,
    ...(raw.replace_media_id ? { replaceMediaId: raw.replace_media_id } : {}),
    priceCredits: raw.price_credits ?? 0,
    series: raw.series ? { title: raw.series.title ?? "", part: raw.series.part, of: raw.series.of } : null,
    confirm: raw.confirm ?? false,
    sentPrompt: raw.sent_prompt ?? null,
    skillIds: raw.skill_ids ?? [],
    generation,
    chatAttachmentId: raw.chat_attachment_id ?? null,
    videoN: raw.video_n ?? null,
    url: raw.url ?? null,
    posterUrl: raw.poster_url ?? null,
    durationSeconds: raw.duration_seconds ?? null,
    width: raw.width ?? null,
    height: raw.height ?? null,
    placed: raw.placed ?? null,
    placeReason: raw.place_reason ?? null,
    placedOn: (raw.placed_on ?? []).map(placement),
  };
}
const REPLY_STATUSES: ReadonlySet<string> = new Set(["publishing", "published", "queued", "failed"]);

/** A reply card's channel and, by kind, its drafts or its deliveries. */
function replyFields(card: BackendActionCard): Partial<ActionCard> {
  const channel = {
    connectionId: card.connection_id ?? null, platform: card.platform ?? null, account: card.account ?? null,
  };
  if (card.kind === "reply_status") {
    return {
      ...channel,
      replyDeliveries: (card.replies ?? []).map((r) => ({
        replyTo: r.reply_to,
        postId: r.post_id ?? null,
        scheduledPostId: r.scheduled_post_id ?? null,
        status: (REPLY_STATUSES.has(r.status ?? "") ? r.status : "failed") as ReplyDelivery["status"],
        at: r.at ?? null,
        url: r.url ?? null,
        code: r.code ?? null,
      })),
    };
  }
  return {
    ...channel,
    maxChars: card.max_chars ?? null,
    creditsPerReply: card.credits_per_reply ?? null,
    needsCredit: card.needs_credit === true,
    covers: card.covers ?? null,
    dismissed: card.dismissed === true,
    replies: (card.replies ?? []).map((r) => ({
      replyTo: r.reply_to,
      author: r.author ?? "",
      authorName: r.author_name ?? null,
      comment: r.comment ?? "",
      parentId: r.parent_id ?? null,
      parentPreview: r.parent_preview ?? null,
      draft: r.draft ?? "",
      answered: r.answered === true,
      issue: r.issue ?? null,
    })),
  };
}

/** An image card's input photos, in order (an image request's too). */
export function cardReferences(raw: BackendActionCard["references"]): ImageCardReference[] {
  return (raw ?? []).map((ref) => ({
    kind: ref.kind, id: ref.id, n: ref.n ?? null, url: ref.url ?? null, ...(ref.role === "example" ? { role: "example" as const } : {}),
  }));
}

/** An image card's place (`target`; an older offer has only its `session_post_id`). */
function cardTarget(card: BackendActionCard): ActionCard["target"] {
  if (card.target?.kind === "chat") return { kind: "chat" };
  const postId = card.target?.kind === "post" ? card.target.session_post_id ?? card.session_post_id : null;
  return postId ? { kind: "post", sessionPostId: postId } : null;
}

export function transformActionCards(raw: BackendActionCard[] | null | undefined): ActionCard[] | undefined {
  const cards = (raw ?? []).filter((card) => card && KINDS.has(card.kind)).map((card): ActionCard => ({
    kind: card.kind,
    action: card.action ?? null,
    code: card.code ?? null,
    postId: card.post_id ?? null,
    sessionPostId: card.session_post_id ?? null,
    scheduledPostIds: card.scheduled_post_ids ?? [],
    connectionIds: card.connection_ids ?? [],
    at: card.at ?? null,
    nextAllowedAt: card.next_allowed_at ?? null,
    focus: card.focus ?? null,
    rangeFrom: card.range_from ?? null,
    rangeTo: card.range_to ?? null,
    issues: card.issues ?? [],
    ...(card.reconnect ? { reconnect: true } : {}),
    ...(card.status ? { status: card.status } : {}),
    // Only the publish cards and receipts carry these: left out (undefined) on every other card.
    offerId: card.offer_id ?? undefined,
    preview: card.preview ?? undefined,
    credits: card.credits ?? undefined,
    ...(card.previews?.length ? {
      previews: card.previews.map((version) => ({
        connectionIds: version.connection_ids ?? [],
        label: version.label ?? "",
        parts: (version.parts ?? []).map((part) => ({
          text: part.text ?? "",
          kind: part.kind === "finisher" || part.kind === "comment" ? part.kind : null,
          media: (part.media ?? []).map((m) => ({ id: m.id, url: m.url ?? null, mimeType: m.mime_type ?? null })),
        })),
      })),
    } : {}),
    expiresAt: card.expires_at ?? undefined,
    taskIds: card.task_ids ?? undefined,
    ...(card.pace_warnings?.length ? {
      paceWarnings: card.pace_warnings.map((w) => ({
        connectionId: w.connection_id, code: w.code, nextAllowedAt: w.next_allowed_at ?? null, minutesAgo: w.minutes_ago ?? null,
      })),
    } : {}),
    prompt: card.prompt ?? null,
    // Only an image offer carries these: left out on every other card.
    ...(card.model ? { model: card.model, priceCredits: card.price_credits ?? null } : {}),
    ...(card.generation && GENERATION_STATUSES.has(card.generation.status) ? {
      generation: {
        id: card.generation.id,
        status: card.generation.status as ImageOfferGeneration["status"],
        errorCode: card.generation.error_code ?? null,
        creditsCharged: card.generation.credits_charged ?? 0,
        imageUrl: card.generation.image_url ?? null,
      },
    } : {}),
    // An image offer's request: an older card has none of these.
    ...(card.kind === "image_offer" ? {
      aspect: card.aspect ?? null,
      resolution: card.resolution ?? null,
      references: cardReferences(card.references),
      target: cardTarget(card),
      replaceMediaId: card.replace_media_id ?? null,
      replacePlace: card.replace_place ? { index: card.replace_place.index, count: card.replace_place.count } : null,
    } : {}),
    // Only an image turn's result carries these.
    ...(card.kind === "image" ? {
      chatPhotoId: card.chat_photo_id ?? null,
      photoN: card.photo_n ?? null,
      sentPrompt: card.sent_prompt ?? null,
      verbatim: card.verbatim ?? null,
      aspect: card.aspect ?? null,
      resolution: card.resolution ?? null,
      references: cardReferences(card.references),
      placed: card.placed
        ? {
          sessionPostId: card.placed.session_post_id, number: card.placed.number ?? null,
          mediaId: card.placed.media_id ?? null, replacedMediaId: card.placed.replaced_media_id ?? null,
          part: card.placed.part ?? null,
        }
        : null,
      placedOn: (card.placed_on ?? []).map(placement),
      replacesOn: (card.replaces_on ?? []).map(placement),
      versionOf: card.version_of ?? null,
      versions: card.versions ?? [],
      saveAs: card.save_as ?? null,
      element: card.element ?? null,
      replacedOn: card.replaced_on
        ? { sessionPostId: card.replaced_on.session_post_id, number: card.replaced_on.number ?? null }
        : null,
      reasonCode: card.reason_code ?? null,
      // An image its turn could not start: where it was to go, for its Try again.
      ...(card.generation ? {} : { target: cardTarget(card), replaceMediaId: card.replace_media_id ?? null }),
      // Short of credits with a cheaper tier the balance covered: "or pick 1K".
      ...(card.affordable_resolution && typeof card.affordable_price_credits === "number"
        ? { affordableResolution: card.affordable_resolution, affordablePriceCredits: card.affordable_price_credits }
        : {}),
      ...(card.retry_at ? { retryAt: card.retry_at } : {}),
      // A carousel's slide, or its deck refused whole: the chat draws them as one strip.
      ...(card.carousel_id ? {
        carouselId: card.carousel_id,
        slide: card.slide ?? null,
        carouselPostId: card.carousel_post_id ?? null,
        slides: card.slides ?? null,
        slideNow: card.slide_now ? {
          mediaId: card.slide_now.media_id,
          position: card.slide_now.position ?? null,
          chatPhotoId: card.slide_now.chat_photo_id ?? null,
          photoN: card.slide_now.photo_n ?? null,
          imageUrl: card.slide_now.image_url ?? null,
        } : null,
      } : {}),
    } : {}),
    ...(card.current ? { current: card.current, currentAt: card.current_at ?? null } : {}),
    ...(card.standing_ids ? { standingIds: card.standing_ids } : {}),
    ...(card.current_connection_ids ? { currentConnectionIds: card.current_connection_ids } : {}),
    ...(card.settled_accounts?.length ? {
      settledAccounts: card.settled_accounts.map((o) => ({ connectionId: o.connection_id, status: o.status })),
    } : {}),
    ...(card.current_times?.length ? { currentTimes: card.current_times.map((t) => ({ connectionId: t.connection_id, at: t.at })) } : {}),
    // Only the reply cards carry these.
    ...(card.kind === "reply_offer" || card.kind === "reply_status" ? replyFields(card) : {}),
    ...(card.kind === "settings_change" ? { setting: settingChange(card.setting) } : {}),
    ...(card.kind === "media_saved" ? {
      savedFiles: (card.saved_files ?? []).map((f) => ({
        assetId: f.asset_id, name: f.name, mediaType: f.media_type,
        durationSeconds: f.duration_seconds ?? null, url: f.url ?? null,
        chatPhotoId: f.chat_photo_id ?? null, photoN: f.photo_n ?? null, audioN: f.audio_n ?? null, width: f.width ?? null, height: f.height ?? null, large: f.large === true,
        voice: f.voice ?? null,
      })),
    } : {}),
    ...(card.kind === "connector_approval" ? {
      connectorCall: card.connector ? {
        connectionId: card.connector.connection_id,
        connector: card.connector.connector,
        providerSlug: card.connector.provider_slug ?? null,
        tool: card.connector.tool,
        args: card.connector.args ?? {},
        destructive: card.connector.destructive === true,
        canAlways: card.connector.can_always !== false && card.connector.destructive !== true,
        status: card.connector.status ?? "pending",
      } : null,
    } : {}),
    ...(card.kind === "setup_change" ? {
      setupChanges: (card.setup_changes ?? []).map((row) => ({
        connectionId: row.connection_id, change: row.change, keys: row.keys ?? [], cancelledAt: row.cancelled_at ?? null,
      })),
      cardFocus: card.card_focus
        ? { postId: card.card_focus.post_id, accountId: card.card_focus.account_id ?? null, panel: card.card_focus.panel }
        : null,
      undone: card.undone === true,
      undoNote: card.undo_note ?? null,
    } : {}),
    // The clip of a video offer or a made video.
    ...((card.kind === "video_offer" || card.kind === "video") && card.video ? { video: videoCard(card.video) } : {}),
  }));
  return cards.length ? cards : undefined;
}
