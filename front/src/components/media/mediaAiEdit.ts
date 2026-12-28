import type { IntlShape } from "react-intl"

import { lastAiVideoModels, type AiVideoModel } from "@/services/aiVideos"
import type { MediaAsset, MediaAssetDetail } from "@/services/mediaLibrary"

import { referenceSeconds, type AiVideoReference } from "./useAiVideoForm"

/** What made a library AI file (`GET /api/media-library/{id}` → `ai`). */
export type MediaAiDetail = NonNullable<MediaAssetDetail["ai"]>
/** One of its inputs: a photo, a start or end photo, a reference clip — gone ones `available: false`. */
export type MediaAiInput = MediaAiDetail["inputs"][number]

/**
 * The most a model's reference clips may run together, in seconds (its card's `max_reference_seconds`); no model:
 * the most any model in the catalogue takes; null while no catalogue says it.
 */
export const referenceSecondsMax = (model: AiVideoModel | null): number | null => model?.max_reference_seconds
  || Math.max(0, ...(lastAiVideoModels()?.models ?? []).filter((m) => m.takes_reference_video).map((m) => m.max_reference_seconds))
  || null

/** Slack over `max_reference_seconds` for a clip stored a hair longer (15.02 s; `models.REFERENCE_SECONDS_SLACK`). */
export const SECONDS_SLACK = 0.05

/**
 * Why a library video cannot be a reference, or null when it can: a model takes clips only up to
 * `max_reference_seconds` together ("if the model allows a reference"). `heldSeconds`: the
 * references already there (and picked) — all of them together run at most that long.
 */
export function referenceRefusal(
  seconds: number | null | undefined, model: AiVideoModel | null, intl: IntlShape, heldSeconds = 0,
): string | null {
  const max = referenceSecondsMax(model)
  if (seconds == null) {
    return intl.formatMessage({ id: "media_edit.reference_unknown_length", defaultMessage: "This video's length is unknown, so it can't be a reference." })
  }
  if (max === null) return null
  if (seconds > max + SECONDS_SLACK) {
    return intl.formatMessage(
      { id: "media_edit.reference_too_long", defaultMessage: "Longer than {max} s, so it can't be a reference video." },
      { max },
    )
  }
  if (heldSeconds + seconds > max + SECONDS_SLACK) {
    return intl.formatMessage(
      { id: "ai_video.reference_total", defaultMessage: "Together the reference videos run over {max} s. Pick a shorter one." },
      { max },
    )
  }
  return null
}

/**
 * Why a library file can't join the reference videos a picker holds, or null: a video, not one already there,
 * and within the model's seconds together with the ones there and picked.
 */
export function referencePickRefusal(
  next: { id?: string; media_type: string; duration_seconds?: number | null },
  model: AiVideoModel | null, intl: IntlShape, held: readonly AiVideoReference[], picked: readonly { duration_seconds?: number | null }[],
): string | null {
  if (next.media_type !== "video") return intl.formatMessage({ id: "ai_video.reference_videos_only", defaultMessage: "Pick a video." })
  if (next.id && held.some((r) => r.id === next.id))
    return intl.formatMessage({ id: "ai_video.reference_held", defaultMessage: "This video is already added." })
  const pickedSeconds = picked.reduce((sum, a) => sum + (a.duration_seconds ?? 0), 0)
  return referenceRefusal(next.duration_seconds, model, intl, referenceSeconds(held) + pickedSeconds)
}

/**
 * The words an Edit puts back: the user's prompt, with the skills they picked themselves (a
 * composer chip, a `/slug` typed) as `/slug`s in front — the ones not typed already; the chat
 * router's own picks (`auto`) it makes again.
 */
export function promptWithSkills(prompt: string, skills: { slug: string; auto?: boolean }[] | null | undefined): string {
  const typed = new Set(prompt.match(/(?:^|\s)\/([\w-]+)/g)?.map((m) => m.trim().slice(1)) ?? [])
  const missing = (skills ?? []).filter((s) => !s.auto && !typed.has(s.slug)).map((s) => `/${s.slug}`)
  return missing.length ? `${missing.join(" ")} ${prompt}` : prompt
}

/** A library video as the window's reference. */
export const assetReference = (asset: Pick<MediaAsset, "id" | "url" | "duration_seconds">): AiVideoReference => ({
  id: asset.id, url: asset.url, posterUrl: null, seconds: asset.duration_seconds ?? null,
})
