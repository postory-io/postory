import { apiRequest } from "./api"
import type { PostMediaResponse } from "./media"
import type { components } from "@/types/api.generated"

/**
 * AI images over
 * `back/app/api/routes/images.py`: the dialog's models with their price, start
 * a generation (with up to 3 input photos), poll it. The models and the
 * reference come from `types/api.generated.ts`; the rest mirrors
 * `back/app/schemas/images.py` by hand, as before.
 */

/** One model with the most one image costs, without and with input photos. */
/** An image model; `subscription` is the local subscription provider that draws it ("codex"), null for an API model. */
export type AiImageModel = components["schemas"]["ImageModelResponse"] & { subscription?: string | null }

export type AiImageModels = Omit<components["schemas"]["ImageModelsResponse"], "models"> & { models: AiImageModel[] }

/** One output size a model draws ("1K" | "2K" | "4K"), with its prices. */
export type AiImageResolution = components["schemas"]["ImageResolutionResponse"]

/** One input photo: a chat photo (sent or not yet) or a post's image. */
export type AiImageReference = components["schemas"]["ImageReference"]

/** "Like the photo": the first input photo's shape, resolved by the server per model. */
export const MATCH_ASPECT = "match"

export type AiImageStatus = "queued" | "running" | "succeeded" | "failed"

/** Why a generation failed (`models/image_generation.IMAGE_GENERATION_ERRORS`); none charged. */
export type AiImageError =
  | "refused_by_provider"
  | "timeout"
  | "no_image"
  | "provider_error"
  | "provider_unavailable"
  | "post_unavailable"
  | "storage_unavailable"
  | "reference_unavailable"
  | "internal_error"
  /** A local run's Codex subscription could not draw it; never in production. */
  | "subscription_logged_out"
  | "subscription_limited"
  | "subscription_unavailable"

export interface AiImageGeneration {
  id: string
  status: AiImageStatus
  error_code: AiImageError | null
  post_id: string | null
  model: string
  aspect: string
  /** The tier drawn (null on a generation from before tiers). */
  resolution?: string | null
  prompt: string
  price_credits: number
  credits_charged: number
  media: (PostMediaResponse & { alt_text?: string | null; asset_id?: string | null }) | null
  /** A library target's file made, while it is in the library. */
  asset_id?: string | null
  asset_url?: string | null
  created_at: string
  references?: AiImageReference[]
  /** The post's media the image took the place of. */
  replace_media_id?: string | null
  /** The prompt the image model drew when it is not `prompt` as typed: written from the words and the post. */
  sent_prompt?: string | null
  /** Every generation of the start, this one first (`variants`): each polled by its id. */
  variant_ids?: string[]
}

export interface GenerateAiImageInput {
  /** The post it goes on; none: the media library (`folderId`, none: General) — the Media page's Generate image. */
  postId?: string | null
  folderId?: string | null
  segmentId?: string | null
  /** A part only the composer has: on no part until the save lists it. */
  unplaced?: boolean
  prompt: string
  model: string
  aspect: string
  /** One of the model's tiers; omitted: its default. */
  resolution?: string | null
  /** One per press of Generate; a retry of the same press reuses it. */
  idempotencyKey: string
  /** Input photos, in order (at most the model's `max_references`). */
  references?: AiImageReference[]
  /** A media of this post the new image takes the place of. */
  replaceMediaId?: string | null
  /** Where it was asked from (analytics only). */
  source?: GenerateAiImageSource | null
  /** The composer's current text of the part (maybe unsaved): the prompt is written from it and the words. */
  postText?: string | null
  /** The user's general or image skills the image follows (their ids); their text goes to the model, same price. */
  skillIds?: string[] | null
  /** Takes of this ask, 1–4: each its own generation at the same price; on a post only the first replaces. */
  variants?: number
}

type GenerateAiImageSource = components["schemas"]["GenerateImageRequest"]["source"]

export async function getAiImageModels(): Promise<AiImageModels> {
  return apiRequest<AiImageModels>("/api/images/models")
}

export async function generateAiImage(input: GenerateAiImageInput): Promise<AiImageGeneration> {
  return apiRequest<AiImageGeneration>("/api/images/generate", {
    method: "POST",
    // A paid call: the idempotency key makes a network replay safe, never a 5xx replay.
    retryOnNetworkError: true,
    retryTransientStatus: false,
    body: {
      ...(input.postId
        ? {
          post_id: input.postId,
          segment_id: input.segmentId ?? null,
          ...(input.unplaced && !input.segmentId ? { unplaced: true } : {}),
        }
        : { target: "library", ...(input.folderId ? { folder_id: input.folderId } : {}) }),
      prompt: input.prompt,
      model: input.model,
      aspect: input.aspect,
      ...(input.resolution ? { resolution: input.resolution } : {}),
      idempotency_key: input.idempotencyKey,
      ...(input.references?.length ? { references: input.references.map(({ kind, id }) => ({ kind, id })) } : {}),
      ...(input.replaceMediaId ? { replace_media_id: input.replaceMediaId } : {}),
      ...(input.source ? { source: input.source } : {}),
      ...(input.postText != null ? { post_text: input.postText } : {}),
      ...(input.skillIds?.length ? { skill_ids: input.skillIds } : {}),
      ...(input.variants && input.variants > 1 ? { variants: input.variants } : {}),
    },
  })
}

export async function getAiImageGeneration(id: string): Promise<AiImageGeneration> {
  return apiRequest<AiImageGeneration>(`/api/images/generations/${id}`)
}
