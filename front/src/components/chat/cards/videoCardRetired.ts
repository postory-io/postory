import type { IntlShape } from "react-intl"

import { currentVideoModel } from "@/components/media/aiVideoText"
import { aiVideoPrice, choiceFor } from "@/components/media/useAiVideoForm"
import type { AiVideoModels } from "@/services/aiVideos"
import type { ChatVideoCard } from "@/types/session"

/** A chat video card whose model was taken off the list, set to its replacement. */
export interface RetiredCardSwitch {
  /** The card as its next Generate sends it: the replacement, its nearest settings, only what it takes, its price. */
  video: ChatVideoCard
  /** The retired model's id (its old generation's prices are not this one's). */
  from: string
  /** What the card says: the switch, then each input left out. */
  notes: string[]
}

/**
 * A card naming a retired model (an old offer or video): never made on another model unasked, so the
 * card moves to the catalogue's replacement as a changed setting — its nearest shape, length and resolution, the
 * price recomputed on it, anything it can't take (an end photo, reference files past its limits) left out and said
 * — and starts only on the user's Generate. Null for a listed model, or a replacement the catalogue can't price.
 */
export function retiredCardSwitch(video: ChatVideoCard, catalogue: AiVideoModels | null, intl: IntlShape): RetiredCardSwitch | null {
  const now = currentVideoModel(video.model, catalogue)
  if (!now?.retiredFrom) return null
  const { model } = now
  const choice = choiceFor(model, { aspect: video.aspect, duration: video.durationS, resolution: video.resolution, sound: video.sound })
  const endFrame = model.frames.includes("last_frame") ? video.endFrame : null
  const referencePhotos = model.takes_reference_photos ? video.referencePhotos.slice(0, model.max_reference_photos) : []
  const referenceVideos = model.takes_reference_video ? video.referenceVideos.slice(0, model.max_reference_videos) : []
  const audios = video.referenceAudios ?? []
  const referenceAudios = model.takes_reference_audio ? audios.slice(0, model.max_reference_audios) : []
  const seconds = referenceVideos.reduce((sum, r) => sum + (r.seconds ?? 0), 0)
  const price = aiVideoPrice(model, choice, !!video.startFrame, seconds)
  if (price === null) return null
  const name = { model: model.label }
  const notes = [
    intl.formatMessage(
      { id: "ai_video.retired_switched", defaultMessage: "{old} is no longer offered, so this video is set to {model}." },
      { old: now.retiredFrom, ...name },
    ),
    ...(video.endFrame && !endFrame ? [intl.formatMessage(
      { id: "ai_video.end_photo_left_out", defaultMessage: "{model} takes no end photo, so it is left out." }, name,
    )] : []),
    ...(referencePhotos.length < video.referencePhotos.length ? [intl.formatMessage(
      { id: "ai_video.retired_photos_left_out", defaultMessage: "{model} takes {max, plural, =0 {no reference photos} one {at most # reference photo} other {at most # reference photos}}, so {count, plural, one {# is} other {# are}} left out." },
      { ...name, max: referencePhotos.length, count: video.referencePhotos.length - referencePhotos.length },
    )] : []),
    ...(referenceVideos.length < video.referenceVideos.length ? [intl.formatMessage(
      { id: "ai_video.retired_videos_left_out", defaultMessage: "{model} takes {max, plural, =0 {no reference videos} one {at most # reference video} other {at most # reference videos}}, so {count, plural, one {# is} other {# are}} left out." },
      { ...name, max: referenceVideos.length, count: video.referenceVideos.length - referenceVideos.length },
    )] : []),
    ...(referenceAudios.length < audios.length ? [intl.formatMessage(
      { id: "ai_video.retired_audios_left_out", defaultMessage: "{model} follows {max, plural, =0 {no audio} one {at most # audio file} other {at most # audio files}}, so {count, plural, one {# is} other {# are}} left out." },
      { ...name, max: referenceAudios.length, count: audios.length - referenceAudios.length },
    )] : []),
  ]
  return {
    from: video.model,
    notes,
    video: {
      ...video, model: model.id, aspect: choice.aspect, durationS: choice.duration, resolution: choice.resolution, sound: choice.sound,
      endFrame, referencePhotos, referenceVideos, referenceAudios, priceCredits: price,
      // The old ask's notes were the retired model's.
      leftOut: [],
    },
  }
}
