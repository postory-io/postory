/**
 * Sessions API service for AI chat session management
 */
import { apiRequest } from "./api";
import { videoDefaults } from "@/lib/aiVideoMemory";
import type { ArchiveOffer, CreateSessionOptions, ReadOnlyPostMedia, SessionDetail, SessionPost, SessionPostPlacement, SendMessageRequest, SharedSource } from "@/types/session";
import type { StudioSurface } from "@/types/studio";
import type { PartInput } from "@/types/post";
import type { SentPost } from "@/types/attachedPost";
import type { ModelOption } from "@/types/reference";
import type { PublishTaskStatus } from "./publish-tasks";
import type { PostMediaResponse } from "./media";
import type { ConnectorResponse } from "@/types/connector";
import { cardDeliveryPostId, cardMediaPostId } from "@/lib/sessionPostMedia";
import { transformScheduledPost, type BackendScheduledPost } from "./scheduled-posts";
import type { ConnectionPlatformSettingsInput, MediaSwap } from "./posts";
import { networkSettingsOf, serializeConnectionPlatformSettings, type BackendPerConnectionSettings } from "./networks";
import { transformAccountSources, type BackendAccountSource } from "@/services/accountSources";
import { cardReferences, transformActionCards, type BackendActionCard } from "@/services/actionCards";
import { transformChatDocuments, transformChatPhotos, type BackendChatDocumentRef, type BackendChatPhotoRef } from "@/services/chatAttachments";

interface CreateSessionResponse { id: string; }

interface BackendChatMessage {
  id?: string | null;
  type: "user" | "post" | "agent" | "thought" | "tool_call" | "error";
  content: string;
  timestamp: string;
  generated_post?: { post: string };
  tool_name?: string;
  tool_failed?: boolean | null;
  tool_error?: string | null;
  source_call_id?: string | null;
  has_widget?: boolean | null;
  connector_name?: string | null;
  kb_sources?: BackendKbSource[] | null;
  account_sources?: BackendAccountSource[] | null;
  cards?: BackendActionCard[] | null;
  attachments?: BackendChatPhotoRef[] | null;
  documents?: BackendChatDocumentRef[] | null;
  attached_posts?: SentPost[] | null;
  client_turn_id?: string | null;
  image_request?: { generation_id: string; references?: BackendActionCard["references"] } | null;
  skills_used?: { id: string; slug: string; name: string; auto?: boolean }[] | null;
  elements_used?: { id: string; slug: string; name: string }[] | null;
  capture?: SharedSource | null;
}

interface BackendSessionPost {
  id: string;
  post: string;
  parts?: string[] | null;
  part_delays?: (number | null)[] | null;
  is_thread?: boolean;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  parent_id: string | null;
  model: string | null;
  db_post_id: string | null;
  saved_draft_id?: string | null;
  accounts_cleared?: boolean;
  topic_tag: string | null;
  community_id: string | null;
  share_with_followers: boolean;
  is_ghost?: boolean;
  social_connection_id: string | null;
  content_platform?: string | null;
  per_connection_settings?: Record<string, BackendPerConnectionSettings & { post_type?: string | null }>;
  placement?: {
    state: SessionPostPlacement["state"]; at?: string | null; connection_ids?: string[] | null; post_id?: string | null;
    published_post_id?: string | null;
    times?: { connection_id: string; at: string }[] | null; partial?: boolean; sent?: SessionPostPlacement["sent"] | null;
    deleted?: boolean; waiting?: SessionPostPlacement["waiting"] | null;
    stoppable?: SessionPostPlacement["stoppable"] | null;
    publishes?: { task_id: string; connection_id: string; at: string }[] | null;
  } | null;
  media_rev?: number;
}

interface BackendDropdownOption {
  slug: string;
  name: string;
  description?: string;
}

interface BackendModelOption extends BackendDropdownOption {
  picked?: boolean;
}

interface BackendArchiveOffer {
  offer_id: string;
  kind: "create" | "manage";
  posts?: {
    session_post_id?: string | null;
    post_id?: string | null;
    preview?: string;
    connection_ids?: string[];
    status?: string | null;
    at?: string | null;
  }[];
  dismissed?: boolean;
}

export interface BackendSessionDetail {
  id: string;
  created_at: string;
  title?: string | null;
  messages: BackendChatMessage[];
  /** The number the next sent file takes in this chat. */
  next_attachment_n?: number;
  latest_post: { post: string } | null;
  posts: BackendSessionPost[];
  archived_posts: BackendSessionPost[];
  selected_post_id: string | null;
  /** Every selected board post; absent from an older server. */
  selected_post_ids?: string[];
  parsed_content: string | null;
  web_search_result: string | null;
  web_search_sources: string[] | null;
  kb_sources: BackendKbSource[] | null;
  archive_offer?: BackendArchiveOffer | null;
  mode: BackendDropdownOption | null;
  post_type: BackendDropdownOption | null;
  model: BackendModelOption | null;
  char_limit: number | null;
  languages: BackendDropdownOption[] | null;
  social_connection_id: string | null;
  social_connection_ids?: string[];
  posts_connection_ids?: string[];
  social_connection_platform: string | null;
  social_connection_username: string | null;
  social_connection_avatar_url: string | null;
  is_owner: boolean;
  owner_name: string | null;
  owner_avatar_url: string | null;
  publish_outcomes?: PublishTaskStatus[] | null;
  board_media?: BackendBoardPostMedia[] | null;
  board_connections?: BackendBoardConnection[] | null;
  board_covers?: { id: string; url: string; file_name: string }[] | null;
  unsent_message?: string | null;
  unsent_reason?: "plan_limit" | null;
  unsent_capture?: SharedSource | null;
  /** The Restore route only: accounts its restore re-armed, whose time passed, or that it could not schedule again. */
  restore?: { rearmed: string[]; passed: string[]; refused: string[] } | null;
  studio_source?: "idea" | "link" | "draft" | "assist" | null;
  surface?: StudioSurface | null;
  created_via?: string | null;
  connectors_available?: boolean;
}

interface BackendKbSource {
  source_id: string;
  title: string;
  url: string | null;
  tags: string[];
}

function transformGeneratedPost(gp: { post: string }) {
  return { post: gp.post };
}

function transformSessionPost(p: BackendSessionPost) {
  return {
    id: p.id,
    post: p.post,
    parts: p.parts ?? null,
    partDelays: p.part_delays ?? null,
    isThread: p.is_thread ?? false,
    createdAt: p.created_at,
    updatedAt: p.updated_at,
    archivedAt: p.archived_at ?? null,
    parentId: p.parent_id ?? null,
    model: p.model ?? null,
    dbPostId: p.db_post_id ?? null,
    savedDraftId: p.saved_draft_id ?? null,
    accountsCleared: p.accounts_cleared ?? false,
    topicTag: p.topic_tag ?? null,
    communityId: p.community_id ?? null,
    shareWithFollowers: p.share_with_followers ?? true,
    isGhost: p.is_ghost ?? false,
    socialConnectionId: p.social_connection_id ?? null,
    contentPlatform: p.content_platform ?? null,
    mediaRev: p.media_rev ?? 0,
    perConnectionSettings: Object.fromEntries(
      Object.entries(p.per_connection_settings || {}).map(([cid, e]) => [cid, {
        contentOverride: e?.content_override ?? null,
        ...(e?.parts_override !== undefined
          ? { partsOverride: e.parts_override }
          : {}),
        topicTag: e?.topic_tag ?? null,
        communityId: e?.community_id ?? null,
        shareWithFollowers: e?.share_with_followers ?? true,
        isGhost: e?.is_ghost ?? false,
        ...(e?.target ? { target: true } : {}),
        ...(typeof e?.post_type === "string" && e.post_type ? { postType: e.post_type } : {}),
        // The account's network settings (a YouTube title and tags, a Pinterest board): the card draws them.
        ...networkSettingsOf(e),
      }])
    ),
    ...(p.placement ? {
      placement: {
        state: p.placement.state,
        at: p.placement.at ?? null,
        connectionIds: p.placement.connection_ids ?? [],
        postId: p.placement.post_id ?? null,
        ...(p.placement.published_post_id ? { publishedPostId: p.placement.published_post_id } : {}),
        ...(p.placement.times?.length ? { times: p.placement.times.map((t) => ({ connectionId: t.connection_id, at: t.at })) } : {}),
        ...(p.placement.partial ? { partial: true } : {}),
        ...(p.placement.deleted ? { deleted: true } : {}),
        ...(p.placement.sent && Object.keys(p.placement.sent).length ? { sent: p.placement.sent } : {}),
        ...(p.placement.waiting && Object.keys(p.placement.waiting).length ? { waiting: p.placement.waiting } : {}),
        ...(p.placement.stoppable && Object.keys(p.placement.stoppable).length ? { stoppable: p.placement.stoppable } : {}),
        ...(p.placement.publishes?.length
          ? { publishes: p.placement.publishes.map((d) => ({ taskId: d.task_id, connectionId: d.connection_id, at: d.at })) } : {}),
      },
    } : {}),
  };
}

function transformDropdownOption(opt: BackendDropdownOption | null) {
  if (!opt) return null;
  const result: { slug: string; name: string; description?: string } = { slug: opt.slug, name: opt.name };
  if (opt.description) result.description = opt.description;
  return result;
}

// The session's model keeps whether the user picked it, so the in-chat composer
// sends it back as theirs.
function transformModelOption(opt: BackendModelOption | null): ModelOption | null {
  const result = transformDropdownOption(opt);
  if (result && opt?.picked === true) return { ...result, picked: true };
  return result;
}

function transformDropdownList(list: BackendDropdownOption[] | null) {
  return list ? list.map((opt) => ({ slug: opt.slug, name: opt.name })) : null;
}

/**
 * THIS IS A WHITELIST. A field the backend sends and this function does not
 * name is dropped here — silently, with no error, no warning and no type
 * complaint, because the result is typed by what is written below rather than
 * by what arrived. The symptom is a card that never appears, which reads like a
 * broken backend. Add the field here in the same change that adds it to the
 * API.
 */
function transformArchiveOffer(offer: BackendArchiveOffer | null | undefined): ArchiveOffer | null {
  if (!offer?.offer_id) return null;
  return {
    offerId: offer.offer_id,
    kind: offer.kind,
    dismissed: Boolean(offer.dismissed),
    posts: (offer.posts ?? []).map((p) => ({
      sessionPostId: p.session_post_id ?? null,
      postId: p.post_id ?? null,
      preview: p.preview ?? "",
      connectionIds: p.connection_ids ?? [],
      status: p.status ?? null,
      at: p.at ?? null,
    })),
  };
}

/**
 * An AI video lands on its post after the turn, by the worker, which leaves the board's `media_rev` as it was:
 * the videos standing on a post move its `mediaRev`, so the read after the video brings it onto the card. Which
 * ones, never how many: a new video in the old one's place leaves the count as it was.
 */
function withLandedVideos(posts: SessionPost[], messages: BackendSessionDetail["messages"]): SessionPost[] {
  const landed = new Map<string, number>();
  for (const card of messages.flatMap((m) => transformActionCards(m.cards) ?? [])) {
    for (const place of card.video?.placedOn ?? []) {
      const which = parseInt((place.mediaId ?? "").slice(0, 8), 16) || 1;
      landed.set(place.sessionPostId, (landed.get(place.sessionPostId) ?? 0) + which);
    }
  }
  return posts.map((post) => landed.has(post.id) ? { ...post, mediaRev: (post.mediaRev ?? 0) + landed.get(post.id)! } : post);
}

/** A board post's media as the owner's card reads it (`BoardPostMedia`): a read-only view of another user's chat. */
interface BackendBoardPostMedia {
  post_id: string;
  media: PostMediaResponse[];
  content: string;
  part_media: PostMediaResponse[];
  segments: { id: string; content: string; media: PostMediaResponse[]; delay_seconds?: number | null }[];
  scheduled_posts?: BackendScheduledPost[];
}

/**
 * A non-owner read (`board_media` present): each card gets its post's media and delivery rows from it,
 * none where the read found none, so it never calls the owner-only reads. The owner's
 * read: posts as they are.
 */
function withReadOnlyMedia(posts: SessionPost[], board: BackendBoardPostMedia[] | null | undefined): SessionPost[] {
  if (!board) return posts;
  const byId = new Map(board.map((b) => [b.post_id, b]));
  return posts.map((post) => {
    const read = byId.get(cardMediaPostId(post) ?? "");
    const readOnlyMedia: ReadOnlyPostMedia = read
      ? {
          media: read.media,
          parts: [
            { content: read.content, media: read.part_media },
            ...read.segments.map((s) => ({ segmentId: s.id, content: s.content, media: s.media, delaySeconds: s.delay_seconds ?? null })),
          ],
        }
      : { media: [], parts: null };
    const readOnlyDeliveries = (byId.get(cardDeliveryPostId(post) ?? "")?.scheduled_posts ?? []).map(transformScheduledPost);
    return { ...post, readOnlyMedia, readOnlyDeliveries };
  });
}

/** An account the chat names, its display fields (`BoardConnection`): a read-only view of another user's chat. */
type BackendBoardConnection = Pick<ConnectorResponse, "id" | "platform" | "platform_user_id" | "platform_username"
  | "platform_display_name" | "platform_avatar_url" | "verified_type">;

/** The owner's accounts as a card's connectors, for display only: nothing past the fields the read gives. */
function transformBoardConnectors(rows: BackendBoardConnection[] | null | undefined): ConnectorResponse[] | null {
  if (!rows) return null;
  return rows.map((row) => ({
    ...row,
    bio: null, processing_status: null, processing_error: null, processing_stage: null,
    posts_fetched_count: null, new_posts_trained: null, connected_at: "",
  }));
}

export function transformSessionDetail(d: BackendSessionDetail): SessionDetail {
  return {
    id: d.id,
    createdAt: d.created_at,
    title: d.title ?? null,
    messages: d.messages.map((m) => ({
      ...(m.id ? { id: m.id } : {}),
      type: m.type,
      content: m.content,
      timestamp: m.timestamp,
      generatedPost: m.generated_post ? transformGeneratedPost(m.generated_post) : undefined,
      toolName: m.tool_name,
      ...(m.tool_failed ? { toolFailed: true } : {}),
      ...(m.tool_error ? { toolError: m.tool_error } : {}),
      ...(m.source_call_id ? { sourceCallId: m.source_call_id } : {}),
      ...(m.has_widget ? { hasWidget: true } : {}),
      ...(m.connector_name ? { connectorName: m.connector_name } : {}),
      kbSources: m.kb_sources
        ? m.kb_sources.map((s) => ({
            sourceId: s.source_id,
            title: s.title,
            url: s.url,
            tags: s.tags ?? [],
          }))
        : undefined,
      accountSources: transformAccountSources(m.account_sources),
      cards: transformActionCards(m.cards),
      ...(m.attachments?.length ? { attachments: transformChatPhotos(m.attachments) } : {}),
      ...(m.documents?.length ? { documents: transformChatDocuments(m.documents) } : {}),
      ...(m.attached_posts?.length ? { attachedPosts: m.attached_posts } : {}),
      ...(m.client_turn_id ? { clientTurnId: m.client_turn_id } : {}),
      ...(m.image_request
        ? { imageRequest: { generationId: m.image_request.generation_id, references: cardReferences(m.image_request.references) } }
        : {}),
      ...(m.skills_used?.length
        ? { skillsUsed: m.skills_used.map((s) => ({ id: s.id, slug: s.slug, name: s.name, auto: Boolean(s.auto) })) }
        : {}),
      ...(m.elements_used?.length ? { elementsUsed: m.elements_used } : {}),
      ...(m.capture ? { capture: m.capture } : {}),
    })),
    latestPost: d.latest_post ? transformGeneratedPost(d.latest_post) : null,
    posts: withLandedVideos(withReadOnlyMedia((d.posts || []).map(transformSessionPost), d.board_media), d.messages),
    archivedPosts: (d.archived_posts || []).map(transformSessionPost),
    selectedPostId: d.selected_post_id,
    selectedPostIds: d.selected_post_ids ?? (d.selected_post_id ? [d.selected_post_id] : []),
    parsedContent: d.parsed_content ?? null,
    webSearchResult: d.web_search_result ?? null,
    webSearchSources: d.web_search_sources ?? null,
    kbSources: d.kb_sources
      ? d.kb_sources.map((s) => ({
          sourceId: s.source_id,
          title: s.title,
          url: s.url,
          tags: s.tags ?? [],
        }))
      : null,
    archiveOffer: transformArchiveOffer(d.archive_offer),
    mode: transformDropdownOption(d.mode),
    postType: transformDropdownOption(d.post_type),
    model: transformModelOption(d.model),
    charLimit: d.char_limit ?? null,
    languages: transformDropdownList(d.languages),
    socialConnectionId: d.social_connection_id ?? null,
    socialConnectionIds: d.social_connection_ids ?? (d.social_connection_id ? [d.social_connection_id] : []),
    postsConnectionIds: d.posts_connection_ids ?? [],
    socialConnectionPlatform: d.social_connection_platform ?? null,
    socialConnectionUsername: d.social_connection_username ?? null,
    socialConnectionAvatarUrl: d.social_connection_avatar_url ?? null,
    isOwner: d.is_owner ?? true,
    ownerName: d.owner_name ?? null,
    unsentMessage: d.unsent_message ?? null,
    unsentReason: d.unsent_reason ?? null,
    unsentCapture: d.unsent_capture ?? null,
    restore: d.restore ?? null,
    ownerAvatarUrl: d.owner_avatar_url ?? null,
    publishOutcomes: d.publish_outcomes ?? null,
    boardConnectors: transformBoardConnectors(d.board_connections),
    boardCovers: d.board_covers ?? null,
    studioSource: d.studio_source ?? null,
    surface: d.surface ?? "posts",
    createdVia: d.created_via ?? null,
    toolConnectorsAvailable: d.connectors_available === true,
    nextAttachmentN: d.next_attachment_n ?? null,
  };
}

/** Create a new AI session with initial message and options */
export async function createSession(options: CreateSessionOptions): Promise<CreateSessionResponse> {
  return apiRequest<CreateSessionResponse>("/api/sessions", {
    method: "POST",
    body: {
      message: options.message,
      mode: options.mode,
      post_type: options.postType,
      model: options.model,
      char_limit: options.charLimit,
      languages: options.languages,
      social_connection_id: options.socialConnectionId || undefined,
      social_connection_ids: options.socialConnectionIds?.length ? options.socialConnectionIds : undefined,
      source_post_id: options.sourcePostId || undefined,
      studio_source: options.studioSource,
      surface: options.surface,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      ...(options.skillIds?.length ? { skill_ids: options.skillIds } : {}),
      ...(options.capture ? { capture: options.capture } : {}),
    },
  });
}

/** Get a session by ID with full details including events */
export async function getSession(id: string): Promise<SessionDetail> {
  const response = await apiRequest<BackendSessionDetail>(`/api/sessions/${id}`, { method: "GET" });
  return transformSessionDetail(response);
}

/** Send a message to an existing session — returns task ID and current session state */
export async function sendMessage(id: string, data: SendMessageRequest): Promise<{ taskId: string; session: SessionDetail }> {
  // Config keys are only written when the caller passed one, so an omitted key
  // still means "unchanged" on the backend — but an explicit `null` survives
  // and clears the value there. `|| undefined` would collapse the two again.
  const body: Record<string, unknown> = {
    message: data.message,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  };
  if (data.model !== undefined) body.model = data.model;
  if (data.modelOnce) body.model_once = true;
  if (data.readyText) body.ready_text = true;
  if (data.postType !== undefined) body.post_type = data.postType;
  if (data.charLimit !== undefined) body.char_limit = data.charLimit;
  if (data.languages !== undefined) body.languages = data.languages;
  if (data.socialConnectionId !== undefined) body.social_connection_id = data.socialConnectionId;
  if (data.socialConnectionIds !== undefined) body.social_connection_ids = data.socialConnectionIds;
  if (data.intent) body.intent = data.intent;
  if (data.postIds) body.post_ids = data.postIds;
  if (data.offerId) body.offer_id = data.offerId;
  if (data.connectorDecision) body.connector_decision = data.connectorDecision;
  if (data.replies) body.replies = data.replies.map((reply) => ({ reply_to: reply.replyTo, text: reply.text }));
  if (data.connectionIds?.length) body.connection_ids = data.connectionIds;
  if (data.translateLanguages) body.translate_languages = data.translateLanguages;
  if (data.attachmentIds?.length) body.attachment_ids = data.attachmentIds;
  if (data.documentIds?.length) body.document_ids = data.documentIds;
  if (data.draftIds?.length) body.draft_ids = data.draftIds;
  if (data.clientTurnId) body.client_turn_id = data.clientTurnId;
  // Sent when given, `[]` too: omitted, a new chat's first turn takes its creation skills.
  if (data.skillIds !== undefined) body.skill_ids = data.skillIds;
  if (data.image) {
    const { image } = data;
    body.image = {
      prompt: image.prompt,
      model: image.model,
      aspect: image.aspect,
      ...(image.resolution ? { resolution: image.resolution } : {}),
      references: image.references.map(({ kind, id, role }) => ({ kind, id, ...(role === "example" ? { role } : {}) })),
      target: image.target.kind === "post" ? { kind: "post", post_id: image.target.postId } : { kind: "chat" },
      ...(image.replaceMediaId ? { replace_media_id: image.replaceMediaId } : {}),
      ...(image.versionOf ? { version_of: image.versionOf } : {}),
      ...(image.beforeMediaId && image.target.kind === "post" && !image.replaceMediaId ? { before_media_id: image.beforeMediaId } : {}),
      ...(image.slideOf ? { slide_of: image.slideOf } : {}),
      idempotency_key: image.idempotencyKey,
      ...(image.offerId ? { offer_id: image.offerId } : {}),
      ...(image.source ? { source: image.source } : {}),
    };
  }
  if (data.imageDefaults && !data.image) {
    const { model, aspect, aspectPicked, resolution, target, editPhotoId, replaceMediaId, versionOf, asked } = data.imageDefaults;
    body.image_defaults = {
      ...(model ? { model } : {}),
      ...(aspect ? { aspect, ...(aspectPicked !== undefined ? { aspect_picked: aspectPicked } : {}) } : {}),
      ...(resolution ? { resolution } : {}),
      ...(editPhotoId ? { edit_photo_id: editPhotoId } : {}),
      ...(replaceMediaId ? { replace_media_id: replaceMediaId } : {}),
      ...(versionOf ? { version_of: versionOf } : {}),
      ...(asked ? { asked } : {}),
      ...(target ? { target: target.kind === "post" ? { kind: "post", post_id: target.postId } : { kind: "chat" } } : {}),
    };
  }
  // The composer's video settings: every plain message carries them, as it does the image's.
  const video = !data.image && !data.video ? data.videoDefaults ?? videoDefaults() : undefined;
  if (video) {
    body.video_defaults = {
      ...(video.model ? { model: video.model } : {}),
      ...(video.aspect ? { aspect: video.aspect } : {}),
      ...(video.durationS ? { duration_s: video.durationS } : {}),
      ...(video.resolution ? { resolution: video.resolution } : {}),
      ...(video.sound != null ? { sound: video.sound } : {}),
      ...(video.referenceVideos?.length ? { reference_videos: video.referenceVideos } : {}),
      ...(video.referenceAudios?.length ? { reference_audios: video.referenceAudios } : {}),
      ...(video.replacePostId && video.replaceMediaId
        ? { replace_post_id: video.replacePostId, replace_media_id: video.replaceMediaId }
        : {}),
      ...(video.asked ? { asked: true } : {}),
    };
  }
  // The UI's language: the Studio writer's tie-breaker when a message reads as
  // Ukrainian and Russian alike. IntlProvider keeps <html lang>
  // on the locale shown.
  const uiLocale = typeof document !== "undefined" ? document.documentElement.lang : "";
  if (uiLocale) body.ui_locale = uiLocale;

  const response = await apiRequest<{ task_id: string; session: BackendSessionDetail }>(`/api/sessions/${id}/messages`, {
    method: "POST",
    // The chat renders its own inline "plan limit reached" notice (with an
    // upgrade CTA) for a 429, so we suppress the global limit modal here to
    // avoid a redundant popup on top of the in-chat message.
    // An image turn's credit refusal comes before anything is in the chat: the
    // app's limit dialog says it (`showLimitDialog`), as on the post card.
    suppressLimitHandler: !data.showLimitDialog,
    body,
  });
  return {
    taskId: response.task_id,
    session: transformSessionDetail(response.session),
  };
}

/** Check the status of an active agent task for a session */
export interface TaskStatus {
  status: "none" | "processing" | "completed" | "failed";
  taskId: string | null;
  error: string | null;
  /** A stopped or dead run is still writing its closing line: the turn is not over. */
  rescuePending: boolean;
  /** This failed turn already ends with its closing line: show no second error. */
  rescued: boolean;
  /** Processing, not started yet: it waits for a free worker. */
  queued?: boolean;
}

/**
 * `waitMs`: while the turn runs, the server waits up to that long (capped at 2.5 s)
 * and answers the moment it ends.
 */
export async function getTaskStatus(sessionId: string, waitMs?: number): Promise<TaskStatus> {
  const response = await apiRequest<{
    status: string; task_id: string | null; error: string | null;
    rescue_pending?: boolean; rescued?: boolean; queued?: boolean;
  }>(`/api/sessions/${sessionId}/task${waitMs ? `?wait_ms=${Math.round(waitMs)}` : ""}`, {
    method: "GET",
  });
  return {
    status: response.status as TaskStatus["status"],
    taskId: response.task_id,
    error: response.error,
    rescuePending: response.rescue_pending ?? false,
    rescued: response.rescued ?? false,
    queued: response.queued ?? false,
  };
}

/** Cancel an active agent task for a session */
export async function cancelTask(sessionId: string): Promise<{ status: "cancelled" | "no_task" }> {
  return apiRequest(`/api/sessions/${sessionId}/task/cancel`, { method: "POST" });
}


export interface ActiveTaskItem {
  sessionId: string;
  taskId: string;
}

export interface ActiveTasks {
  sessions: ActiveTaskItem[];
  limit: number;
}

/** Return all chat tasks currently running for the user and the concurrency cap. */
export async function getUserActiveTasks(): Promise<ActiveTasks> {
  const response = await apiRequest<{
    sessions: { session_id: string; task_id: string }[];
    limit: number;
  }>(`/api/sessions/active-task`, { method: "GET" });
  return {
    sessions: response.sessions.map((s) => ({ sessionId: s.session_id, taskId: s.task_id })),
    limit: response.limit,
  };
}

/** Delete a session by ID */
export async function deleteSession(sessionId: string, signal?: AbortSignal): Promise<void> {
  await apiRequest<void>(`/api/sessions/${sessionId}`, { method: "DELETE", signal });
}

/** Set the posts selected in a session: the whole selection, [] for none. */
export async function selectSessionPost(sessionId: string, postIds: string[]): Promise<SessionDetail> {
  const response = await apiRequest<BackendSessionDetail>(`/api/sessions/${sessionId}/select-post`, {
    method: "POST",
    body: { post_ids: postIds },
  });
  return transformSessionDetail(response);
}

/** Update a post directly (for inline editing, bypasses agent) */
export async function updateSessionPost(
  sessionId: string,
  postId: string,
  data: {
    post?: string;
    /** Replace-all: full new ordered list of thread parts (with per-part media). */
    parts?: PartInput[];
    topicTag?: string | null;
    communityId?: string | null;
    shareWithFollowers?: boolean;
    isGhost?: boolean;
    socialConnectionId?: string | null;
    connectionContentOverrides?: Record<string, string | null>;
    connectionPartsOverrides?: Record<string, Array<{ content: string }> | null>;
    connectionPlatformSettings?: Record<string, ConnectionPlatformSettingsInput>;
    eventDate?: string;
    /** Replace-all: the accounts the card is for (its main one first or anywhere; the rest are marked). */
    targetConnectionIds?: string[];
    /** Images that take an attachment's picture with this save. */
    mediaSwaps?: MediaSwap[];
  },
): Promise<SessionDetail> {
  const body: Record<string, unknown> = {};
  if (data.post !== undefined) {
    body.post = data.post;
  }
  if (data.parts !== undefined) {
    body.parts = data.parts.map((p, index) => ({
      ...(p.id !== undefined ? { id: p.id } : {}),
      content: p.content,
      media_ids: p.mediaIds,
      // A part's wait (parts 2..N); omitted keeps the stored one.
      ...(index > 0 && p.delaySeconds !== undefined ? { delay_seconds: p.delaySeconds } : {}),
    }));
  }
  if (data.topicTag !== undefined) {
    body.topic_tag = data.topicTag;
  }
  if (data.communityId !== undefined) {
    body.community_id = data.communityId;
  }
  if (data.shareWithFollowers !== undefined) {
    body.share_with_followers = data.shareWithFollowers;
  }
  if (data.isGhost !== undefined) {
    body.is_ghost = data.isGhost;
  }
  if (data.socialConnectionId !== undefined) {
    body.social_connection_id = data.socialConnectionId;
  }
  if (data.connectionContentOverrides !== undefined) {
    body.connection_content_overrides = data.connectionContentOverrides;
  }
  if (data.connectionPartsOverrides !== undefined) {
    body.connection_parts_overrides = data.connectionPartsOverrides;
  }
  if (data.connectionPlatformSettings !== undefined) {
    // Each network's own settings too (Instagram's post type, X's reply settings).
    body.connection_platform_settings = serializeConnectionPlatformSettings(data.connectionPlatformSettings);
  }
  if (data.eventDate !== undefined) body.event_date = data.eventDate;
  if (data.targetConnectionIds !== undefined) body.target_connection_ids = data.targetConnectionIds;
  if (data.mediaSwaps?.length) body.media_swaps = data.mediaSwaps;
  const response = await apiRequest<BackendSessionDetail>(`/api/sessions/${sessionId}/posts/${postId}`, {
    method: "PUT",
    body,
  });
  return transformSessionDetail(response);
}

/** Save the chat's default accounts — where new posts go: a delta (`add` / `remove`) or the whole
 *  list (`ids`). Posts already in the chat keep their own accounts. */
export async function setChatAccounts(
  sessionId: string,
  change: { ids?: string[]; add?: string[]; remove?: string[] },
): Promise<SessionDetail> {
  const body: Record<string, unknown> = {};
  if (change.ids !== undefined) body.social_connection_ids = change.ids;
  if (change.add?.length) body.add = change.add;
  if (change.remove?.length) body.remove = change.remove;
  const response = await apiRequest<BackendSessionDetail>(`/api/sessions/${sessionId}/accounts`, { method: "PUT", body });
  return transformSessionDetail(response);
}

/** Delete a post directly (bypasses agent) */
export async function deleteSessionPost(sessionId: string, postId: string, hard = false): Promise<SessionDetail> {
  const url = hard
    ? `/api/sessions/${sessionId}/posts/${postId}?hard=true`
    : `/api/sessions/${sessionId}/posts/${postId}`;
  const response = await apiRequest<BackendSessionDetail>(url, {
    method: "DELETE",
  });
  return transformSessionDetail(response);
}

/** Restore an archived post by creating a new active copy */
export async function restoreSessionPost(sessionId: string, postId: string): Promise<SessionDetail> {
  const response = await apiRequest<BackendSessionDetail>(`/api/sessions/${sessionId}/posts/${postId}/restore`, {
    method: "POST",
  });
  return transformSessionDetail(response);
}

/** An archive offer's Cancel: nothing is archived and the card reads cancelled. */
export async function dismissArchiveOffer(sessionId: string, offerId: string): Promise<SessionDetail> {
  const response = await apiRequest<BackendSessionDetail>(
    `/api/sessions/${sessionId}/archive-offers/${encodeURIComponent(offerId)}/dismiss`,
    { method: "POST" },
  );
  return transformSessionDetail(response);
}

/** A reply card's Cancel: its unsent drafts are removed and the card reads cancelled. */
export async function dismissReplyOffer(sessionId: string, offerId: string): Promise<SessionDetail> {
  const response = await apiRequest<BackendSessionDetail>(
    `/api/sessions/${sessionId}/reply-offers/${encodeURIComponent(offerId)}/dismiss`,
    { method: "POST" },
  );
  return transformSessionDetail(response);
}

/** A settings card's Undo: the setting a typed ask changed goes back to what it was. */
export async function undoSettingsChange(sessionId: string, offerId: string): Promise<SessionDetail> {
  const response = await apiRequest<BackendSessionDetail>(
    `/api/sessions/${sessionId}/settings-changes/${encodeURIComponent(offerId)}/undo`,
    { method: "POST" },
  );
  return transformSessionDetail(response);
}

/** A post setup card's Undo: exactly the change that card shows, or a coded 409. */
export async function undoSetupChange(sessionId: string, offerId: string): Promise<SessionDetail> {
  const response = await apiRequest<BackendSessionDetail>(
    `/api/sessions/${sessionId}/setup-changes/${encodeURIComponent(offerId)}/undo`,
    { method: "POST" },
  );
  return transformSessionDetail(response);
}

/** Split every part over the account's per-post limit where it breaks (free X: 280). */
export async function fitSessionPost(sessionId: string, postId: string, socialConnectionId: string): Promise<SessionDetail> {
  const response = await apiRequest<BackendSessionDetail>(`/api/sessions/${sessionId}/posts/${postId}/fit`, {
    method: "POST",
    body: { social_connection_id: socialConnectionId },
  });
  return transformSessionDetail(response);
}

/** Permanently delete an archived post from history */
export async function deleteArchivedSessionPost(sessionId: string, postId: string): Promise<SessionDetail> {
  const response = await apiRequest<BackendSessionDetail>(`/api/sessions/${sessionId}/posts/${postId}/archived`, {
    method: "DELETE",
  });
  return transformSessionDetail(response);
}
