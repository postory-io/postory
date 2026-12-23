import type { IntlShape } from "react-intl"
import { OWN_AI_KEYS } from "@/edition/aiKeys"
import { lastAiVideoModels, type AiVideoLeftOut, type AiVideoModel, type AiVideoModels } from "@/services/aiVideos"
import { MODEL_AUDIO_TYPES } from "@/lib/mediaTypes"

import { providerName, subscriptionProviderOf } from "@/lib/localAi"
import { cloudLines } from "@/lib/cloudLines";

/**
 * The AI video words shared by the dialog and the chat's video cards: why a
 * generation failed or was refused (by its code), why a post's video
 * went to the library instead, a model's badges and a shape's name.
 */

/** Refusals of a start the dialog words by their code (a 422 / 429 before anything is paid). */
export const AI_VIDEO_START_REFUSALS: ReadonlySet<string> = new Set([
  "rate_limited", "too_many_running", "prompt_required", "prompt_too_long", "media_rules",
  "replace_not_found", "post_not_editable", "part_out_of_range", "model_unknown", "model_retired",
  "aspect_not_supported", "duration_not_supported", "resolution_not_supported", "sound_not_supported",
  "frame_not_supported", "target_not_supported", "reference_unavailable", "reference_not_image", "reference_jpeg",
  "reference_not_supported", "too_many_references", "reference_too_long", "reference_not_video",
  "reference_photo_not_supported", "too_many_reference_photos", "frame_with_references", "session_not_found",
  "reference_audio_not_supported", "too_many_reference_audios", "reference_audio_length", "reference_audio_format",
  "reference_not_audio",
  "queue_unavailable",
  // Continue a video: a model that can't, or a start photo beside a last-frame continuation.
  "continue_not_supported", "continue_with_start_frame",
  // Recreate in 1080p: the clip is 1080p already, too long for that upscaler, or of no known size.
  "upscaler_unknown", "upscale_not_needed", "upscale_too_long", "upscale_size_unknown",
  // Change video: no words, a model that takes no photos or this clip's length, a clip of no known size.
  "change_prompt_required", "changer_unknown", "change_photos_not_supported", "change_too_long", "change_too_short",
  "change_size_unknown",
  // A local subscription's model refused at the start: its provider is off, logged out, limited or down.
  "subscription_logged_out", "subscription_limited", "subscription_unavailable",
])

/** An element as the owner of its files: English writes the possessive into the name, the other languages into their sentence. */
const ownerName = (slug: string, intl: IntlShape) => (intl.locale === "en" ? `@${slug}'s` : `@${slug}`)

/** What a video model (by its chat key, never its id: the front knows no model id), an upscaler or a changer (by its key) is good at: the words of its card in back
 * `videos/catalog/`. One without a line here shows the server's own, which is English. */
export function aiVideoToolSummary(kind: "model" | "upscaler" | "changer", tool: { key: string; summary: string }, intl: IntlShape): string {
  switch (`${kind}:${tool.key}`) {
    case "model:seedance-2.6":
      return intl.formatMessage({ id: "ai_video.model_summary_seedance", defaultMessage: "Best quality: ads, cinematic shots, complex motion, up to 30 s. No real people in photos." })
    case "model:seedance-2.5-draft":
      return intl.formatMessage({ id: "ai_video.model_summary_seedance_draft", defaultMessage: "Seedance 2.5 as a cheap 480p draft: keep the take you like, then recreate it in 1080p and save most of the price." })
    case "model:happywan":
      return intl.formatMessage({ id: "ai_video.model_summary_happywan_times", defaultMessage: "Real people from their own photo, beside your product, place and voice. Up to 45 s in one take. Slower: about 4 minutes for a short clip, up to 30 for a long 1080p one; small print can blur." })
    case "model:grok-imagine-lite":
      return intl.formatMessage({ id: "ai_video.model_summary_grok", defaultMessage: "Real people from their photo, and the cheapest quick clip: up to 15 s." })
    case "changer:flux":
      return intl.formatMessage({ id: "ai_video.changer.summary_flux", defaultMessage: "Change what your words say: add, remove or swap a thing, restyle the scene. Cheap." })
    case "changer:kling":
      return intl.formatMessage({ id: "ai_video.changer.summary_kling", defaultMessage: "Swap a person or a thing for the one in your photo, same motion. Takes photos." })
    case "upscaler:bytedance_standard":
      return intl.formatMessage({ id: "ai_video.upscaler.summary_bytedance", defaultMessage: "A modest quality boost, super cheap." })
    case "upscaler:flux":
      return intl.formatMessage({ id: "ai_video.upscaler.summary_flux", defaultMessage: "The best quality, fast: faces and text come out sharpest." })
    default:
      return tool.summary
  }
}

/** The subscription a video model id makes it on, by name ("Grok"); null for an API model. */
export function aiVideoSubscriptionName(model: string | null | undefined, nameOf?: (provider: string) => string): string | null {
  const provider = subscriptionProviderOf(model)
  return provider ? (nameOf ?? providerName)(provider) : null
}

/** A local subscription's failure, naming the provider when it is known. */
function subscriptionFailureText(code: string, name: string | null, intl: IntlShape): string | null {
  switch (code) {
    case "subscription_logged_out":
      return name
        ? intl.formatMessage({ id: "ai_video.failed_subscription_logged_out", defaultMessage: "Your {name} subscription isn't logged in. Connect your account, then try again." }, { name })
        : intl.formatMessage({ id: "ai_video.failed_subscription_logged_out_any", defaultMessage: "Your subscription isn't logged in. Connect your account, then try again." })
    case "subscription_limited":
      return name
        ? intl.formatMessage({ id: "ai_video.failed_subscription_limited", defaultMessage: "Your {name} subscription usage limit is reached. Pick another model, or try again later." }, { name })
        : intl.formatMessage({ id: "ai_video.failed_subscription_limited_any", defaultMessage: "Your subscription usage limit is reached. Pick another model, or try again later." })
    case "subscription_unavailable":
      return name
        ? intl.formatMessage({ id: "ai_video.failed_subscription_unavailable", defaultMessage: "Your {name} subscription isn't available: local AI isn't running, or {name} is off in Settings." }, { name })
        : intl.formatMessage({ id: "ai_video.failed_subscription_unavailable_any", defaultMessage: "Local AI isn't running. Start it, then try again." })
    case "subscription_lost":
      return name
        ? intl.formatMessage({ id: "ai_video.failed_subscription_lost", defaultMessage: "The local AI bridge restarted before your {name} video was saved. Make it again." }, { name })
        : intl.formatMessage({ id: "ai_video.failed_subscription_lost_any", defaultMessage: "The local AI bridge restarted before the video was saved. Make it again." })
    default:
      return null
  }
}


/**
 * Why a generation failed or was refused before it started, in the user's words. `model`: the video's model, whose
 * subscription a `subscription_*` line names (`subscription`: that name from the provider list).
 */
export function aiVideoFailureText(
  code: string, intl: IntlShape,
  extra?: {
    retryAt?: number | null; limit?: number | null; issue?: string | null; model?: string | null; subscription?: string | null; replacement?: string | null
    /** Names the models by (none: the one this page read last). */
    catalogue?: AiVideoModels | null
  },
): string {
  const local = subscriptionFailureText(code, extra?.subscription ?? aiVideoSubscriptionName(extra?.model), intl)
  if (local) return local
  switch (code) {
    case "model_retired": {
      // Taken off the list: never made on its stand-in unasked — the user picks it and presses again.
      const gone = retiredVideoModel(extra?.model, extra?.catalogue)
      const replacement = videoModelLabel(extra?.replacement ?? gone?.replacement, extra?.catalogue)
      return gone && replacement
        ? intl.formatMessage({ id: "ai_video.failed_model_retired", defaultMessage: "{model} is no longer offered. Pick {replacement} and try again." }, { model: gone.label, replacement })
        : intl.formatMessage({ id: "ai_video.failed_model_retired_any", defaultMessage: "This model is no longer offered. Pick another and try again." })
    }
    case "rate_limited":
      if (extra?.retryAt && extra.retryAt <= Date.now())  // a chat's card read after the wait
        return intl.formatMessage({ id: "ai_video.failed_rate_limited_over", defaultMessage: "That was the hourly limit of 10 videos. You can try again now." })
      return extra?.retryAt
        ? intl.formatMessage({ id: "ai_video.failed_rate_limited", defaultMessage: "That's 10 videos this hour — try again at {time}." },
          { time: intl.formatTime(extra.retryAt, { hour: "2-digit", minute: "2-digit" }) })
        : intl.formatMessage({ id: "ai_video.failed_rate_limited_later", defaultMessage: "That's 10 videos this hour — try again later." })
    case "too_many_running":
      return extra?.limit
        ? intl.formatMessage({ id: "ai_video.failed_running_limit", defaultMessage: "{limit, plural, one {# video} other {# videos}} at once is the most. Start this one when another is done." }, { limit: extra.limit })
        : intl.formatMessage({ id: "ai_video.failed_running_limit_any", defaultMessage: "You already have the most videos being made at once. Start this one when another is done." })
    case "prompt_required":
      return intl.formatMessage({ id: "ai_video.failed_prompt_required", defaultMessage: "Say what should happen." })
    case "prompt_too_long":
      return intl.formatMessage({ id: "ai_video.failed_prompt_too_long", defaultMessage: "That description is too long. Shorten it and try again." })
    case "media_rules":
      return extra?.issue
        ? intl.formatMessage({ id: "ai_video.failed_media_rules_issue", defaultMessage: "This post can't take the video: {issue}" }, { issue: extra.issue })
        : intl.formatMessage({ id: "ai_video.failed_media_rules", defaultMessage: "This post's channels can't take another video. Remove its other media and try again." })
    case "replace_not_found":
      return intl.formatMessage({ id: "ai_video.failed_replace_gone", defaultMessage: "The video to replace is no longer on the post. Generate a new one instead." })
    case "post_not_editable":
    case "part_out_of_range":
      return intl.formatMessage({ id: "ai_video.failed_post", defaultMessage: "This post can't take media right now: it may be publishing." })
    case "aspect_not_supported":
    case "duration_not_supported":
    case "resolution_not_supported":
    case "sound_not_supported":
    case "frame_not_supported":
    case "reference_not_supported":
    case "too_many_references":
    case "model_unknown":
      return intl.formatMessage({ id: "ai_video.failed_choice", defaultMessage: "This model can't make that combination. Change the settings and try again." })
    case "reference_photo_not_supported":
      return intl.formatMessage({ id: "ai_video.failed_scene_photo", defaultMessage: "This model can't put a photo into the scene. Pick a way below." })
    case "frame_with_references":
      return intl.formatMessage({ id: "ai_video.failed_frame_with_photos", defaultMessage: "A video can't start on a photo and also put photos into the scene. Pick a way below." })
    case "reference_unavailable":
      return intl.formatMessage({ id: "ai_video.failed_reference_gone", defaultMessage: "A photo, video or audio can't be used any more. Pick another and try again." })
    case "reference_photo_not_supported":
      return intl.formatMessage({ id: "ai_video.failed_reference_photo", defaultMessage: "This model can't put a photo into the video. Pick a model that takes reference photos, or remove them." })
    case "continue_not_supported":
      return intl.formatMessage({ id: "ai_video.failed_continue_not_supported", defaultMessage: "This model can't continue a video. Pick one that can and try again." })
    case "continue_with_start_frame":
      return intl.formatMessage({ id: "ai_video.failed_continue_with_start_frame", defaultMessage: "This part starts on the video's last frame. Remove the start photo and try again." })
    case "frame_with_references":
      return intl.formatMessage({ id: "ai_video.failed_frame_with_references", defaultMessage: "A video can't start or end on a photo and also use references. Remove one and try again." })
    case "reference_audio_not_supported":
      return intl.formatMessage({ id: "ai_video.failed_reference_audio", defaultMessage: "This model can't follow audio. Pick a model that takes audio, or remove it." })
    case "reference_audio_length":
      return intl.formatMessage({ id: "ai_video.failed_reference_audio_length", defaultMessage: "The audio is too short or too long for this model." })
    case "reference_audio_format":
    case "reference_not_audio":
      return intl.formatMessage({ id: "ai_video.failed_reference_audio_format", defaultMessage: "The audio must be an MP3 or WAV file." })
    case "too_many_reference_audios":
      return intl.formatMessage({ id: "ai_video.failed_too_many_reference_audios", defaultMessage: "That's more audio files than this model takes. Remove some and try again." })
    case "too_many_reference_photos":
      return intl.formatMessage({ id: "ai_video.failed_too_many_reference_photos", defaultMessage: "That's more reference photos than this model takes. Remove some and try again." })
    case "reference_too_long":
      return intl.formatMessage({ id: "ai_video.failed_reference_too_long", defaultMessage: "The reference videos run longer than this model takes." })
    case "reference_not_video":
      return intl.formatMessage({ id: "ai_video.failed_reference_not_video", defaultMessage: "The reference must be a video." })
    case "reference_not_image":
    case "reference_jpeg":
    case "frame_unreadable":
      return intl.formatMessage({ id: "ai_video.failed_reference_not_image", defaultMessage: "We couldn't read that photo. Try a JPEG or PNG image." })
    case "real_person_refused":
      return intl.formatMessage(
        { id: "ai_video.failed_real_person", defaultMessage: "{model, select, none {This model} other {{model}}} takes a realistic person only as a character created from words, not from a photo. Create the character from a description, or use a model that takes any character." },
        { model: videoModelLabel(extra?.model, extra?.catalogue) ?? "none" },
      )
    case "refused_by_provider":
      return intl.formatMessage({ id: "ai_video.failed_refused", defaultMessage: "The model wouldn't make that video. Try another photo or description." })
    case "output_flagged":
      return intl.formatMessage({ id: "ai_video.failed_output_flagged", defaultMessage: "The model's own check held this video back, which can happen to harmless ones. Try again, or change what is said." })
    case "timeout":
      return intl.formatMessage({ id: "ai_video.failed_timeout", defaultMessage: "We couldn't get the video." })
    case "provider_unavailable":
    case "queue_unavailable":
      if (OWN_AI_KEYS && code === "provider_unavailable") return intl.formatMessage({ id: "ai.no_key_cloud", defaultMessage: "This server has no working AI key for this model. Its administrator sets one in the server's .env file, or adds credits to the Postory Cloud account it is linked to." })
      return intl.formatMessage({ id: "ai_video.failed_unavailable", defaultMessage: "Video generation is unavailable right now — not because of your request." })
    case "library_full":
      return intl.formatMessage({ id: "ai_video.failed_library_full", defaultMessage: "Your library is full. Free some space and try again." })
    case "edit_size_differs":
      return intl.formatMessage({ id: "ai_video.failed_edit_size", defaultMessage: "These videos differ in frame size, so they can't be joined without re-encoding. Pick videos of the same size." })
    case "edit_sound_differs":
      return intl.formatMessage({ id: "ai_video.failed_edit_sound", defaultMessage: "These videos have different sound formats, so they can't be joined without re-encoding." })
    case "edit_formats_differ":
      return intl.formatMessage({ id: "ai_video.failed_edit_format", defaultMessage: "These videos use different video formats, so they can't be joined without re-encoding." })
    case "edit_cut_not_possible":
      return intl.formatMessage({ id: "ai_video.failed_edit_cut", defaultMessage: "We couldn't cut this video at that second: it is too long or too large for an exact cut. Pick a start a few seconds away." })
    case "edit_range_invalid":
      return intl.formatMessage({ id: "ai_video.failed_edit_range", defaultMessage: "That range isn't inside the video. Pick seconds the video has, at least half a second." })
    case "edit_nothing":
      return intl.formatMessage({ id: "ai_video.failed_edit_nothing", defaultMessage: "Say which videos to join, or which seconds of a video to keep, cut or replace." })
    case "edit_audio_range":
      return intl.formatMessage({ id: "ai_video.failed_edit_audio_range", defaultMessage: "The sound has to start inside the video, and from a second the audio has." })
    case "edit_too_many":
      return intl.formatMessage({ id: "ai_video.failed_edit_too_many", defaultMessage: "A new video can be made of up to 10 parts." })
    case "edit_failed":
      return intl.formatMessage({ id: "ai_video.failed_edit", defaultMessage: "We couldn't edit this video: a file may be damaged." })
    case "video_too_large":
      return intl.formatMessage({ id: "ai_video.failed_too_large", defaultMessage: "The video came out too large to save. Try a shorter or lower-quality one." })
    case "credit_limit":
      return intl.formatMessage({ id: "ai_video.failed_credit_limit", defaultMessage: "Not enough credits for this video." })
    case "trial_limit":
      return cloudLines.videoTrialLimit?.(intl.formatMessage) ?? aiVideoFailureText("failed", intl)
    case "plan_limit":
      return cloudLines.videoPlanLimit?.(intl.formatMessage) ?? aiVideoFailureText("failed", intl)
    case "too_many_frames":
      return intl.formatMessage({ id: "ai_video.failed_too_many_frames", defaultMessage: "A video can start and end on a photo, no more than two. Remove one and try again." })
    case "video_target_unavailable":
      return intl.formatMessage({ id: "ai_video.failed_post_gone", defaultMessage: "That post is no longer in this chat. Say where the video goes and try again." })
    case "upscale_not_needed":
      return intl.formatMessage({ id: "ai_video.failed_upscale_not_needed", defaultMessage: "This video is 1080p already." })
    case "upscale_too_long":
      return intl.formatMessage({ id: "ai_video.failed_upscale_too_long", defaultMessage: "This video is too long for that upscaler, even in parts. Pick another one, or cut the video into shorter ones." })
    case "upscale_size_unknown":
    case "upscaler_unknown":
      return intl.formatMessage({ id: "ai_video.failed_upscale_size", defaultMessage: "This video can't be recreated in 1080p." })
    case "change_prompt_required":
      return intl.formatMessage({ id: "ai_video.failed_change_prompt", defaultMessage: "Say what to change in the video." })
    case "change_photos_not_supported":
      return intl.formatMessage({ id: "ai_video.failed_change_photos", defaultMessage: "This model takes words only. Remove the photos or pick the other model." })
    case "change_too_long":
      return intl.formatMessage({ id: "ai_video.failed_change_too_long", defaultMessage: "This video is too long for that model. Pick the other one." })
    case "change_too_short":
      return intl.formatMessage({ id: "ai_video.failed_change_too_short", defaultMessage: "This video is too short for that model. Pick the other one." })
    case "change_size_unknown":
    case "changer_unknown":
      return intl.formatMessage({ id: "ai_video.failed_change_size", defaultMessage: "This video can't be changed." })
    case "session_not_found":
    case "target_not_supported":
      return intl.formatMessage({ id: "ai_video.failed_target_gone", defaultMessage: "That chat is gone. Open the dialog again from where you want the video." })
    // The answer was lost: the video may be running and paid for, so no word on the charge. Asked again, it is the same.
    case "start_failed":
      return intl.formatMessage({ id: "backdrop.error.failed", defaultMessage: "Something went wrong. Try again." })
    default:
      return intl.formatMessage({ id: "ai_video.failed_generic", defaultMessage: "Something went wrong. Try again." })
  }
}

/** A post's clip that went to the library instead (`placed: false`), its toast's words. */
export function aiVideoPlaceText(reason: string | null | undefined, intl: IntlShape): string {
  switch (reason) {
    case "media_rules":
      return intl.formatMessage({ id: "ai_video.placed_library_rules", defaultMessage: "Your video is in the library: the post's channels couldn't take it." })
    case "part_gone":
      return intl.formatMessage({ id: "ai_video.placed_library_part", defaultMessage: "Your video is in the library: that part of the post was removed." })
    default:
      return intl.formatMessage({ id: "ai_video.placed_library", defaultMessage: "Your video is in the library: the post couldn't take it." })
  }
}

/** A shape's name. */
export function aiVideoAspectLabel(aspect: string, intl: IntlShape): string {
  if (aspect === "9:16") return intl.formatMessage({ id: "ai_video.aspect_tall", defaultMessage: "Tall 9:16" })
  if (aspect === "1:1") return intl.formatMessage({ id: "ai_video.aspect_square", defaultMessage: "Square 1:1" })
  if (aspect === "16:9") return intl.formatMessage({ id: "ai_video.aspect_wide", defaultMessage: "Wide 16:9" })
  return aspect
}

/** The shortest reference audio any model takes (seconds; the server's `models.REFERENCE_AUDIO_MIN_SECONDS`). */
export const REFERENCE_AUDIO_MIN_SECONDS = 2

/**
 * The reference audio a video can follow, in seconds: at least the server's minimum, at most what `model` takes
 * (no model: the most any model in the catalogue takes); `most` null while no catalogue says it.
 */
export function referenceAudioSeconds(model?: AiVideoModel | null, catalogue: AiVideoModels | null = lastAiVideoModels()): [number, number | null] {
  const most = model?.max_reference_audio_seconds
    || Math.max(0, ...(catalogue?.models ?? []).filter((m) => m.takes_reference_audio).map((m) => m.max_reference_audio_seconds))
  return [REFERENCE_AUDIO_MIN_SECONDS, most || null]
}

/** A library audio as a reference audio tile holds it. */
export const assetAudio = (asset: { id: string; url: string; file_name: string; duration_seconds?: number | null }) => ({
  id: asset.id, url: asset.url as string | null, name: asset.file_name, seconds: asset.duration_seconds ?? null,
})

/** How long reference audio runs together (seconds; an unknown length counts 0). */
export const audioSeconds = (audios: readonly { seconds: number | null }[]) => audios.reduce((sum, a) => sum + (a.seconds ?? 0), 0)

/** The audio a model reads (`references.AUDIO_MIMES`): MP3 and WAV. */
export const REFERENCE_AUDIO_TYPES = MODEL_AUDIO_TYPES

/**
 * Why a library file can't be a reference audio (MP3 or WAV, its length within the model's), or null.
 * `heldSeconds`: the audio already there and picked — all of it together runs at most the model's
 * `max_reference_audio_seconds`; `heldIds`: the ones already there.
 */
export function referenceAudioRefusal(
  next: { id?: string; media_type: string; mime_type?: string | null; duration_seconds?: number | null }, intl: IntlShape,
  heldSeconds = 0, heldIds: readonly string[] = [], model?: AiVideoModel | null,
): string | null {
  const [least, most] = referenceAudioSeconds(model)
  if (next.id && heldIds.includes(next.id))
    return intl.formatMessage({ id: "ai_video.reference_audio_held", defaultMessage: "This audio is already added." })
  if (next.media_type !== "audio" || !REFERENCE_AUDIO_TYPES.includes(next.mime_type ?? ""))
    return intl.formatMessage({ id: "ai_video.reference_audio_only", defaultMessage: "Pick an MP3 or a WAV file." })
  const seconds = next.duration_seconds ?? 0
  if (seconds < least - 0.2 || (most !== null && seconds > most + 0.2))
    return most !== null
      ? intl.formatMessage({ id: "ai_video.reference_audio_length", defaultMessage: "Pick audio {least} to {most} seconds long." }, { least, most })
      : intl.formatMessage({ id: "ai_video.reference_audio_short", defaultMessage: "Pick audio at least {least} seconds long." }, { least })
  if (most !== null && heldSeconds + seconds > most + 0.2)
    return intl.formatMessage({ id: "ai_video.reference_audio_total", defaultMessage: "Together the audio runs over {most} s. Pick a shorter file." }, { most })
  return null
}

/** The pseudo model of an edit (`videos.edit`): the user's own clips joined, trimmed or cut — copied, no AI model, free. */
export const VIDEO_EDIT_MODEL = "postory/edit"

export const isVideoEdit = (model: string | null | undefined): boolean => model === VIDEO_EDIT_MODEL

/**
 * What the front knows of a stored model id, read from the catalogue (`GET /api/videos/models`): never
 * from the id itself. `catalogue` omitted (or not read yet): the one this page read last (`lastAiVideoModels`).
 */
type Catalogue = AiVideoModels | null | undefined
const read = (catalogue: Catalogue) => catalogue ?? lastAiVideoModels()

/** A model or tool taken off the list (its id, or an upscaler's key): its old name and what stands in for it; null for any other. */
export function retiredVideoModel(model: string | null | undefined, catalogue?: Catalogue): { label: string; replacement: string } | null {
  return (model && read(catalogue)?.retired?.[model]) || null
}

/** The upscaler a row's model names (its id or key), a retired one's by its stand-in; null for any other model. */
function upscalerOf(model: string | null | undefined, catalogue: Catalogue) {
  const c = read(catalogue)
  if (!model || !c) return null
  const id = c.retired?.[model]?.replacement ?? model
  return c.upscalers?.find((u) => u.id === id || u.key === id) ?? null
}

/** The changer a row's model names, a retired one's by its stand-in; null for any other model. */
function changerOf(model: string | null | undefined, catalogue: Catalogue) {
  const c = read(catalogue)
  if (!model || !c) return null
  const id = c.retired?.[model]?.replacement ?? model
  return c.changers?.find((ch) => ch.id === id || ch.key === id) ?? null
}

/** A row made by an upscaler: a 1080p copy of a clip, not a new take. */
export const isVideoUpscale = (model: string | null | undefined, catalogue?: Catalogue): boolean => !!upscalerOf(model, catalogue)

/** A row made by a changer: the same clip with something changed in it. */
export const isVideoChange = (model: string | null | undefined, catalogue?: Catalogue): boolean => !!changerOf(model, catalogue)

/** An upscaler's or a changer's name, by the model id a row of theirs carries (a retired one's own); null for any other model. */
export function videoToolLabel(model: string | null | undefined, catalogue?: Catalogue): string | null {
  const tool = upscalerOf(model, catalogue) ?? changerOf(model, catalogue)
  if (!tool) return null
  return retiredVideoModel(model, catalogue)?.label ?? tool.label
}

/** The name a row made with `model` shows: a model's, a tool's, or a retired one's own; null when unknown. */
export function videoModelLabel(model: string | null | undefined, catalogue?: Catalogue): string | null {
  if (!model) return null
  const c = read(catalogue)
  return retiredVideoModel(model, c)?.label ?? c?.models.find((m) => m.id === model)?.label ?? videoToolLabel(model, c)
}

/** The maker (`maker`) of the model, upscaler or changer a row names; null for a retired or unknown one. */
export function videoMakerOf(model: string | null | undefined, catalogue?: Catalogue): string | null {
  const c = read(catalogue)
  if (!model || !c || c.retired?.[model]) return null
  return c.models.find((m) => m.id === model)?.maker ?? upscalerOf(model, c)?.maker ?? changerOf(model, c)?.maker ?? null
}

/**
 * The model a photo of a real person is made with: the catalogue's `people_model`, or — where the clip carries photos,
 * clips or audio that one can't take — the model that takes real people and all of them (HappyWan); null when none does.
 */
export function peopleVideoModel(
  catalogue: AiVideoModels | null | undefined,
  carries: { photos?: number; videos?: number; audios?: number } = {},
): AiVideoModel | null {
  const takes = (m: AiVideoModel) => (!carries.photos || m.takes_reference_photos) && (!carries.videos || m.takes_reference_video)
    && (!carries.audios || m.takes_reference_audio)
  const first = catalogue?.models.find((m) => m.id === catalogue.people_model)
  if (first && takes(first)) return first
  return catalogue?.models.find((m) => m.people_ok && takes(m)) ?? null
}

/**
 * The model a stored choice names, as it can be made now: itself when listed; a retired one's replacement
 * (`retiredFrom` its old name: a changed setting the user sees and presses Generate for, never a silent swap);
 * null for one the catalogue lacks.
 */
export function currentVideoModel(model: string | null | undefined, catalogue: AiVideoModels | null | undefined):
  { model: AiVideoModel; retiredFrom: string | null } | null {
  if (!model || !catalogue) return null
  const listed = catalogue.models.find((m) => m.id === model)
  if (listed) return { model: listed, retiredFrom: null }
  const gone = catalogue.retired?.[model]
  const stand = gone ? catalogue.models.find((m) => m.id === gone.replacement) : null
  return gone && stand ? { model: stand, retiredFrom: gone.label } : null
}

/** The short side Recreate in 1080p brings a clip to; a smaller clip offers it. */
export const UPSCALE_TARGET = 1080
/** The target as a resolution label ("1080p"): a format, the same in every language. */
export const UPSCALE_TARGET_LABEL = `${UPSCALE_TARGET}p`
/** How far under it a clip may be and still be 1080p (an upscaler rounds: Flux makes 1076), as the server's. */
export const UPSCALE_SLACK = 16

/** A clip of known size whose short side is under 1080 less the slack (and not an upscale already): it offers Recreate in 1080p. */
export const canUpscale = (width: number | null | undefined, height: number | null | undefined, model?: string | null, catalogue?: Catalogue): boolean =>
  !!width && !!height && Math.min(width, height) < UPSCALE_TARGET - UPSCALE_SLACK && !isVideoUpscale(model, catalogue)

type EditPart = { n?: number | null; seconds: number | null; start?: number | null; end?: number | null }

/** `0:05`, `1:02.5`: a time in a video as people say it. */
export function videoClock(seconds: number | null | undefined): string {
  const value = Math.max(0, seconds ?? 0)
  const minutes = Math.floor(value / 60)
  const rest = value - minutes * 60
  const whole = Math.abs(rest - Math.round(rest)) < 0.05
  return whole ? `${minutes}:${String(Math.round(rest)).padStart(2, "0")}` : `${minutes}:${rest.toFixed(1).padStart(4, "0")}`
}

/** An edit's name by its parts: whole clips joined, one range of one clip trimmed, else edited. */
export function videoEditLabel(parts: readonly EditPart[], intl: IntlShape): string {
  const whole = (p: EditPart) => p.start == null && p.end == null
  if (parts.length > 1 && parts.every(whole)) return intl.formatMessage({ id: "ai_video.edit.joined", defaultMessage: "Joined video" })
  if (parts.length === 1) return intl.formatMessage({ id: "ai_video.edit.trimmed", defaultMessage: "Trimmed video" })
  return intl.formatMessage({ id: "ai_video.edit.edited", defaultMessage: "Edited video" })
}

/** What an edit is made of, in order: "Video 1 0:05–0:08, Video 2". */
export function videoEditSources(parts: readonly EditPart[], intl: IntlShape): string {
  return intl.formatList(parts.map((p) => {
    const name = p.n
      ? intl.formatMessage({ id: "ai_video.edit.video_n", defaultMessage: "Video {n}" }, { n: p.n })
      : intl.formatMessage({ id: "ai_video.edit.a_video", defaultMessage: "a video" })
    if (p.start == null && p.end == null) return name
    return `${name} ${videoClock(p.start)}–${videoClock(p.end ?? p.seconds)}`
  }), { type: "unit" })
}

/** The models that take a kind, as a line names them (the server's `element_refs._family`): a family all of whose
 * models take it by its name, any other by its own — "Seedance or HappyWan"; null where none does. */
function takerName(takers: AiVideoModels["models"], catalogue: AiVideoModels | null, intl: IntlShape): string | null {
  const names = new Set(takers.map((m) => (
    (catalogue?.models ?? []).every((x) => x.family !== m.family || takers.includes(x)) ? m.family : m.label)));
  return names.size ? intl.formatList([...names], { type: "disjunction" }) : null;
}

/**
 * Why an element's files are left out of a clip, one line per reason and kind (the server's
 * `element_refs.notes` in the page's words): "Grok Imagine Lite doesn't take @anna's videos — Seedance does."
 */
export function videoLeftOutLines(
  leftOut: readonly AiVideoLeftOut[] | undefined,
  { modelId, side, catalogue, intl }: { modelId: string; side: "start" | "end"; catalogue: AiVideoModels | null; intl: IntlShape },
): string[] {
  if (!leftOut?.length) return [];
  const model = catalogue?.models.find((m) => m.id === modelId);
  const label = model?.label ?? videoModelLabel(modelId, catalogue) ?? modelId;
  const lines: string[] = [];
  for (const reason of ["frame", "model", "limit"] as const) {
    for (const kind of ["photo", "video"] as const) {
      const group = leftOut.filter((l) => l.reason === reason && l.kind === kind);
      if (!group.length) continue;
      const owners = intl.formatList([...new Set(group.map((l) => ownerName(l.slug, intl)))], { type: "conjunction" });
      const count = group.reduce((sum, l) => sum + (l.count || 0), 0);
      if (reason === "frame") {
        lines.push(intl.formatMessage(
          { id: "ai_video.left_out.frame", defaultMessage: "{side, select, end {It ends} other {It starts}} on a photo, so {owners} {kind, select, video {videos} other {photos}} are left out." },
          { side, owners, kind },
        ));
      } else if (reason === "model") {
        const takers = (catalogue?.models ?? []).filter((m) => (kind === "photo" ? m.takes_reference_photos : m.takes_reference_video));
        lines.push(intl.formatMessage(
          { id: "ai_video.left_out.model", defaultMessage: "{model} doesn't take {owners} {kind, select, video {videos} other {photos}}{taker, select, none {.} other { — {taker} does.}}" },
          { model: label, owners, kind, taker: takerName(takers, catalogue, intl) ?? "none" },
        ));
      } else {
        lines.push(intl.formatMessage(
          { id: "ai_video.left_out.limit", defaultMessage: "{model} takes at most {max} reference {kind, select, video {videos} other {photos}}, so {count, plural, one {one of {owners} {kind, select, video {videos} other {photos}} is} other {# of {owners} {kind, select, video {videos} other {photos}} are}} left out." },
          { model: label, max: (kind === "photo" ? model?.max_reference_photos : model?.max_reference_videos) ?? 0, count, owners, kind },
        ));
      }
    }
  }
  return [...lines, ...voiceLeftOutLines(leftOut, { model, label, side, catalogue, intl })];
}

/**
 * A voice's sample left out, one line per reason, in the server's words (`element_refs._voice_note`):
 * "Grok Imagine Lite doesn't take @maya-voice's voice — Seedance does."
 */
function voiceLeftOutLines(
  leftOut: readonly AiVideoLeftOut[],
  { model, label, side, catalogue, intl }: {
    model: AiVideoModels["models"][number] | undefined; label: string; side: "start" | "end"; catalogue: AiVideoModels | null; intl: IntlShape
  },
): string[] {
  const lines: string[] = [];
  for (const reason of ["frame", "model", "limit", "unread"] as const) {
    const group = leftOut.filter((l) => l.kind === "audio" && l.reason === reason);
    if (!group.length) continue;
    const owners = intl.formatList([...new Set(group.map((l) => ownerName(l.slug, intl)))], { type: "conjunction" });
    if (reason === "frame") {
      lines.push(intl.formatMessage(
        { id: "ai_video.left_out.voice_frame", defaultMessage: "{side, select, end {It ends} other {It starts}} on a photo, so {owners} voice is left out: a video that starts or ends on a photo follows no audio." },
        { side, owners },
      ));
    } else if (reason === "model") {
      const taker = takerName((catalogue?.models ?? []).filter((m) => m.takes_reference_audio), catalogue, intl);
      lines.push(intl.formatMessage(
        { id: "ai_video.left_out.voice_model", defaultMessage: "{model} doesn't take {owners} voice{taker, select, none {.} other { — {taker} does.}}" },
        { model: label, owners, taker: taker ?? "none" },
      ));
    } else if (reason === "limit") {
      lines.push(intl.formatMessage(
        { id: "ai_video.left_out.voice_limit", defaultMessage: "{model} follows at most {max} audio files, {seconds} s together, so {owners} voice is left out." },
        { model: label, max: model?.max_reference_audios ?? 0, seconds: model?.max_reference_audio_seconds ?? 0, owners },
      ));
    } else {
      lines.push(intl.formatMessage(
        { id: "ai_video.left_out.voice_unread", defaultMessage: "{owners} voice sample is still being read, so it is left out — try again in a minute." },
        { owners },
      ));
    }
  }
  return lines;
}
