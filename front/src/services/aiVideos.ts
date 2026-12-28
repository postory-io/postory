import { apiRequest } from "./api"
import type { AttachedMedia } from "./mediaLibrary"
import type { components } from "@/types/api.generated"

/**
 * AI videos over `back/app/api/routes/videos.py`: the
 * dialog's models (each choice's price), start a generation, poll it.
 * The shapes come from `types/api.generated.ts`.
 */

/**
 * One model; `subscription` is the local subscription provider that makes it ("grok"), null for an API
 * model. Listed only while Postory runs locally with that provider on, priced 0.
 */
export type AiVideoModel = components["schemas"]["VideoModelResponse"] & { subscription?: string | null }
export type AiVideoModels = Omit<components["schemas"]["VideoModelsResponse"], "models"> & { models: AiVideoModel[] }
/** An upscaler the chat's Video settings list under the models. */
export type AiVideoUpscalerModel = components["schemas"]["VideoUpscalerResponse"]
/** A changer as the chat's Video settings list it: it changes a video the message sends or names. */
export type AiVideoChangerModel = components["schemas"]["VideoChangerResponse"]
/** A start or end photo: a chat photo, a post's media or a library file (an image). */
export type AiVideoFrameRef = components["schemas"]["VideoFrameRef"]

/** A reference video the clip follows: a library file, a post's or a chat's video. */
export type AiVideoReferenceRef = components["schemas"]["VideoReferenceRef"]
/** An audio the clip follows: a library file, a post's, or a chat's. */
export type AiVideoAudioRef = components["schemas"]["VideoAudioRef"]

/** `[resolution][aspect][seconds][sound "on" | "off"]` → credits. */
export type AiVideoPriceMatrix = AiVideoModel["prices"]

export type AiVideoStatus = "queued" | "running" | "finalizing" | "succeeded" | "failed"

type GenerationResponse = components["schemas"]["VideoGenerationResponse"]

/** One generation, as the poll answers it; `media` is the post's video once it is on the post. */
export type AiVideoGeneration = Omit<GenerationResponse, "status" | "media"> & {
  status: AiVideoStatus
  media?: AttachedMedia | null
}

/** Where the clip goes. */
export type AiVideoTarget =
  | { kind: "library"; folderId?: string | null }
  | { kind: "post"; postId: string; segmentId?: string | null; unplaced?: boolean; postText?: string | null; offerId?: string | null }
  | { kind: "chat"; sessionId: string; offerId?: string | null }

export interface GenerateAiVideoInput {
  source?: components["schemas"]["GenerateVideoRequest"]["source"]
  model: string
  prompt: string
  aspect: string
  durationS: number
  resolution: string
  sound: boolean
  startFrame: AiVideoFrameRef | null
  endFrame: AiVideoFrameRef | null
  target: AiVideoTarget
  /** A post's video the new one takes the place of (Regenerate). */
  replaceMediaId?: string | null
  /** Videos the clip follows (a model with `takes_reference_video`); their seconds are priced. */
  referenceVideos?: AiVideoReferenceRef[] | null
  /** Photos of what appears in the clip (a logo, a product; `takes_reference_photos`), sent whole, never as frames. */
  referencePhotos?: AiVideoFrameRef[] | null
  /** Library audio the clip moves to (a model with `takes_reference_audio`). */
  referenceAudios?: AiVideoAudioRef[] | null
  /** Send `prompt` to the model verbatim: no writer, no skills applied. */
  promptAsIs?: boolean
  /** The video this clip continues from its end, one video in parts: as the model's `continues_by` says. */
  continueVideo?: AiVideoReferenceRef | null
  /** The skills recorded with it (their ids). */
  skillIds?: string[] | null
  /** False: the `@slug` elements add no files — the set the window's quote showed is sent as it is. */
  elementReferences?: boolean
  /** Takes of this ask, 1–4: each its own generation at the quoted price; on a post only the first replaces. */
  variants?: number
  /** One per press of Generate; a retry of the same press reuses it. */
  idempotencyKey: string
}

/** An element whose files the clip takes: `photos` / `videos` / `audios` are 1-based places in the quoted references. */
export interface AiVideoElementUse {
  slug: string
  name: string
  category: string
  photos: number[]
  videos: number[]
  /** A voice's sample among `reference_audios`; absent when it brings none. */
  audios?: number[]
}

/** An element's files the clip leaves out, and why: `audio` is a voice's sample, left out `unread` (its length not read yet) too. */
export interface AiVideoLeftOut {
  slug: string
  name: string
  kind: "photo" | "video" | "audio"
  count: number
  reason: "frame" | "model" | "limit" | "unread"
}

/**
 * `POST /api/videos/quote`: the set a Generate would send — the request's own references, then the
 * files of the `@slug` elements its words and skills name — and its price. Typed here until the contract is
 * regenerated with it.
 */
export interface AiVideoQuote {
  model: string
  price_credits: number
  reference_photos: (AiVideoFrameRef & { url?: string | null })[]
  reference_videos: (AiVideoReferenceRef & { seconds: number })[]
  /** The request's own audio, then the samples of the voices its `@slug`s name. */
  reference_audios?: components["schemas"]["VideoAudioUsed"][]
  element_map: AiVideoElementUse[]
  left_out: AiVideoLeftOut[]
  max_reference_photos: number
}

/** The catalogue last read on this page: what a helper with no catalogue of its own names a stored model by. */
let lastRead: AiVideoModels | null = null

export async function getAiVideoModels(): Promise<AiVideoModels> {
  const read = await apiRequest<AiVideoModels>("/api/videos/models")
  lastRead = read
  return read
}

/** The catalogue this page read last (`GET /api/videos/models`), or null before any read. */
export const lastAiVideoModels = (): AiVideoModels | null => lastRead

/** Forget it (tests). */
export function forgetAiVideoModels(): void {
  lastRead = null
}

const frame = (ref: AiVideoFrameRef | null) => (ref ? { kind: ref.kind, id: ref.id } : null)

/** The request body `/generate` and `/quote` share. */
function videoBody(input: Omit<GenerateAiVideoInput, "idempotencyKey">) {
  const { target } = input
  return {
    ...(input.source ? { source: input.source } : {}),
    model: input.model,
    prompt: input.prompt,
    ...(input.promptAsIs ? { prompt_as_is: true } : {}),
    ...(input.skillIds?.length ? { skill_ids: input.skillIds } : {}),
    aspect: input.aspect,
    duration_s: input.durationS,
    resolution: input.resolution,
    sound: input.sound,
    ...(input.startFrame ? { start_frame: frame(input.startFrame) } : {}),
    ...(input.endFrame ? { end_frame: frame(input.endFrame) } : {}),
    target: target.kind,
    ...(target.kind === "library" && target.folderId ? { folder_id: target.folderId } : {}),
    ...(target.kind === "post"
      ? {
          post_id: target.postId,
          ...(target.segmentId ? { segment_id: target.segmentId } : {}),
          ...(target.unplaced && !target.segmentId ? { target_unplaced: true } : {}),
          ...(target.postText != null ? { post_text: target.postText } : {}),
          ...(target.offerId ? { offer_id: target.offerId } : {}),
        }
      : {}),
    ...(target.kind === "chat"
      ? { session_id: target.sessionId, ...(target.offerId ? { offer_id: target.offerId } : {}) }
      : {}),
    ...(input.replaceMediaId ? { replace_media_id: input.replaceMediaId } : {}),
    ...(input.referenceVideos?.length
      ? { reference_videos: input.referenceVideos.map((ref) => ({ kind: ref.kind, id: ref.id })) }
      : {}),
    ...(input.referencePhotos?.length
      ? { reference_photos: input.referencePhotos.map((ref) => ({ kind: ref.kind, id: ref.id })) }
      : {}),
    ...(input.referenceAudios?.length
      ? { reference_audios: input.referenceAudios.map((ref) => ({ kind: ref.kind, id: ref.id })) }
      : {}),
    ...(input.continueVideo ? { continue_video: { kind: input.continueVideo.kind, id: input.continueVideo.id } } : {}),
    ...(input.elementReferences === false ? { element_references: false } : {}),
  }
}

export async function generateAiVideo(input: GenerateAiVideoInput): Promise<AiVideoGeneration> {
  return apiRequest<AiVideoGeneration>("/api/videos/generate", {
    method: "POST",
    // A paid call: the idempotency key makes a network replay safe, never a 5xx replay.
    retryOnNetworkError: true,
    retryTransientStatus: false,
    // The quote prices one take: `variants` goes with the start alone.
    body: {
      ...videoBody(input), idempotency_key: input.idempotencyKey,
      ...(input.variants && input.variants > 1 ? { variants: input.variants } : {}),
    },
  })
}

/** The references a Generate of this request would send, its elements' among them, and its price; nothing is made. */
export async function quoteAiVideo(input: Omit<GenerateAiVideoInput, "idempotencyKey">, signal?: AbortSignal): Promise<AiVideoQuote> {
  return apiRequest<AiVideoQuote>("/api/videos/quote", { method: "POST", body: videoBody(input), signal })
}

/** A clip's references and the `@slug`s of the elements some of them are. */
export interface AiVideoReferenceSet {
  photos: readonly { kind: string; id: string }[]
  videos: readonly { kind: string; id: string }[]
  audios: readonly { kind: string; id: string }[]
  elements: readonly { slug: string }[]
  start?: { kind: string; id: string } | null
  end?: { kind: string; id: string } | null
}

const referenceSet = (set: AiVideoReferenceSet) => {
  const refs = (files: readonly { kind: string; id: string }[]) => files.map((f) => ({ kind: f.kind, id: f.id }))
  return {
    reference_photos: refs(set.photos), reference_videos: refs(set.videos), reference_audios: refs(set.audios), elements: set.elements.map((e) => e.slug),
    ...(set.start ? { start_frame: refs([set.start])[0] } : {}), ...(set.end ? { end_frame: refs([set.end])[0] } : {}),
  }
}

/** A checked offer's prompt, written for `before`, fitted to `after` (a fast-model call, free); null: it could not be. */
export async function refitVideoPrompt(input: {
  model: string
  prompt: string
  before: AiVideoReferenceSet
  after: AiVideoReferenceSet
  continueVideo?: { kind: string; id: string } | null
}, signal?: AbortSignal): Promise<string | null> {
  const { prompt } = await apiRequest<components["schemas"]["RefitVideoPromptResponse"]>("/api/videos/refit-prompt", {
    method: "POST", signal,
    body: {
      model: input.model, prompt: input.prompt, ...referenceSet(input.after), before: referenceSet(input.before),
      ...(input.continueVideo ? { continue_video: { kind: input.continueVideo.kind, id: input.continueVideo.id } } : {}),
    },
  })
  return prompt ?? null
}

export async function getAiVideoGeneration(id: string): Promise<AiVideoGeneration> {
  return apiRequest<AiVideoGeneration>(`/api/videos/generations/${id}`)
}

/**
 * The videos of the user's posts that are not on them: still being made, or made in the last day and kept in the
 * library because the post could not take them.
 */
export async function getPostVideoGenerations(): Promise<AiVideoGeneration[]> {
  return (await apiRequest<{ generations: AiVideoGeneration[] }>("/api/videos/generations")).generations
}

/** Recreate in 1080p: one upscaler on one video, priced on it; `refusal` the code it can't take it with. */
export interface AiVideoUpscaler {
  /** The upscaler's key, as the catalogue's `upscalers` name it. */
  key: string
  label: string
  summary: string
  price_credits: number
  expected_seconds: number
  max_seconds: number
  /** The longest clip it makes in one go: a longer one is split. */
  part_seconds: number
  /** Over 1: this clip is split into that many parts, each made 1080p, and joined back; the price is the whole clip's. */
  parts: number
  width: number
  height: number
  refusal: string | null
}

export interface AiVideoUpscaleOptions {
  video: { kind: string; id: string; seconds: number; width: number | null; height: number | null; resolution: string | null }
  needs_upscale: boolean
  upscalers: AiVideoUpscaler[]
  default: AiVideoUpscaler["key"]
}

/** The upscalers priced on this video; nothing is made. */
export async function getUpscaleOptions(video: AiVideoReferenceRef): Promise<AiVideoUpscaleOptions> {
  return apiRequest<AiVideoUpscaleOptions>("/api/videos/upscale/options", { method: "POST", body: { video } })
}

/** Start the upscale: a new video in the chat (`sessionId`) or the library (`folderId`); the original stays. */
export async function startUpscale(input: {
  video: AiVideoReferenceRef
  upscaler: AiVideoUpscaler["key"]
  sessionId?: string | null
  folderId?: string | null
  /** The chat's offer card this press spends: the card shows what it makes. */
  offerId?: string | null
  /** The press's key when the caller keeps one (a start whose answer was lost); else a fresh one. */
  idempotencyKey?: string
}): Promise<AiVideoGeneration> {
  return apiRequest<AiVideoGeneration>("/api/videos/upscale", {
    method: "POST",
    // A paid call: the key makes a network replay safe, never a 5xx replay.
    retryOnNetworkError: true,
    retryTransientStatus: false,
    body: {
      video: input.video,
      upscaler: input.upscaler,
      ...(input.sessionId ? { session_id: input.sessionId } : {}),
      ...(input.folderId ? { folder_id: input.folderId } : {}),
      ...(input.offerId ? { offer_id: input.offerId } : {}),
      idempotency_key: input.idempotencyKey ?? crypto.randomUUID(),
    },
  })
}

/** Change video: a changer's key, as the catalogue's `changers` name it. */
export type AiVideoChangerKey = string
/** One changer priced on one video and this many photos; `refusal` the code it can't take them with. */
export type AiVideoChanger = Omit<components["schemas"]["ChangerOption"], "key"> & { key: AiVideoChangerKey }
export type AiVideoChangeOptions = Omit<components["schemas"]["ChangeOptionsResponse"], "changers" | "default"> & {
  changers: AiVideoChanger[]
  default: AiVideoChangerKey
}

/** Both changers priced on this video with `photos` photos (0 or more changes the refusals and the default); nothing is made. */
export async function changeOptions(video: AiVideoReferenceRef, photos: number): Promise<AiVideoChangeOptions> {
  return apiRequest<AiVideoChangeOptions>("/api/videos/change/options", { method: "POST", body: { video, photos } })
}
