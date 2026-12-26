import type { IntlShape } from "react-intl"

import type { ComposerFill, ComposerPhoto } from "@/components/chat/imageMode/useComposerImageSettings"
import { choiceFor } from "@/components/media/useAiVideoForm"
import type { AiVideoModels } from "@/services/aiVideos"
import type { ChatPhoto, ChatVideoCard, ChatVideoFrame } from "@/types/session"

/** The refusals whose card offers its two ways: a photo for the scene on a model that takes none, or beside a frame. */
export const VIDEO_CHOICE_CODES: ReadonlySet<string> = new Set(["reference_photo_not_supported", "frame_with_references"])

export type VideoChoiceWay = "draw" | "scene"

/** Why, over a card that offers the two ways; without them the refusal's own words say what to change (`aiVideoFailureText`). */
export function videoChoiceText(code: string, intl: IntlShape): string {
  return code === "frame_with_references"
    ? intl.formatMessage({ id: "ai_video.failed_frame_with_photos", defaultMessage: "A video can't start on a photo and also put photos into the scene. Pick a way below." })
    : intl.formatMessage({ id: "ai_video.failed_scene_photo", defaultMessage: "This model can't put a photo into the scene. Pick a way below." })
}

function framePhoto(frame: ChatVideoFrame): ComposerPhoto | null {
  if (frame.kind === "chat_photo") return { kind: "chat_photo", photo: { id: frame.id, url: frame.url, ...(frame.n ? { n: frame.n } : {}) } }
  return frame.kind === "library" ? { kind: "library", assetId: frame.id, url: frame.url, name: "" } : null
}

/** "Photo 2 and Photo 3", or "these photos" when one has no number. */
function named(frames: ChatVideoFrame[], intl: IntlShape): string {
  if (frames.some((f) => !f.n)) return intl.formatMessage({ id: "ai_video.choice.these_photos", defaultMessage: "these photos" })
  return intl.formatList(frames.map((f) => intl.formatMessage({ id: "media_edit.photo_n", defaultMessage: "Photo {n}" }, { n: f.n })), { type: "conjunction" })
}

/** The model that puts the photos into the scene: the card's own when it takes them, else the catalogue's first that does. */
export function sceneModel(video: ChatVideoCard, catalogue: AiVideoModels | null) {
  const models = catalogue?.models ?? []
  return models.find((m) => m.id === video.model && m.takes_reference_photos) ?? models.find((m) => m.takes_reference_photos) ?? null
}

/**
 * A refused card's way, put in the composer to send (never sent): `draw` — the start frame drawn
 * first with the scene's photos in it, then brought to life on the same model; `scene` — every photo put into the
 * scene, no frame, on the model that takes them (the Video pill moves to it, its settings kept nearest).
 */
export function videoChoiceFill(video: ChatVideoCard, way: VideoChoiceWay, catalogue: AiVideoModels | null, intl: IntlShape): ComposerFill | null {
  const frame = video.startFrame ?? video.endFrame
  const scene = video.referencePhotos ?? []
  if (!scene.length) return null
  const all = frame ? [frame, ...scene] : scene
  const photos = all.map(framePhoto).filter((p): p is ComposerPhoto => !!p)
  const prompt = video.prompt
  if (way === "draw") {
    return {
      photos,
      text: frame
        ? intl.formatMessage(
          { id: "ai_video.choice.draw_text", defaultMessage: "First draw {frame} with {scene} in it, then bring that picture to life: {prompt}" },
          { frame: named([frame], intl), scene: named(scene, intl), prompt },
        )
        : intl.formatMessage(
          { id: "ai_video.choice.draw_scene_text", defaultMessage: "First draw a picture with {scene} in it, then bring it to life: {prompt}" },
          { scene: named(scene, intl), prompt },
        ),
    }
  }
  const model = sceneModel(video, catalogue)
  if (!model) return null
  return {
    photos,
    text: intl.formatMessage(
      { id: "ai_video.choice.scene_text", defaultMessage: "Put {photos} into the scene: {prompt}" },
      { photos: named(all, intl), prompt },
    ),
    video: {
      model: model.id,
      choice: choiceFor(model, { aspect: video.aspect, duration: video.durationS, resolution: video.resolution, sound: video.sound }),
    },
  }
}

/**
 * The model refused a photo as a real person: its "Create the character from words", put in the composer to send.
 * It takes a face only when Seedream drew it from words alone, so the words ask for that person alone,
 * drawn again on Seedream 5.5 from words — never the clip's scene, place or script ("…").
 * A saved character is named by its @name, its new picture
 * to take the old one's place; else the photos are named, riding along only when one has no number.
 */
export function realPersonFill(video: ChatVideoCard, intl: IntlShape): ComposerFill | null {
  const characters = (video.elementMap ?? []).filter((e) => e.category === "character" && e.photos.length > 0)
  if (characters.length) {
    return {
      text: intl.formatMessage(
        { id: "ai_video.choice.redraw_character", defaultMessage: "Redraw {names} as a character on Seedream 5.5: the same look, from a description in words. If I like it, put it in {names} in place of the old picture." },
        { names: intl.formatList(characters.map((e) => `@${e.slug}`), { type: "conjunction" }) },
      ),
    }
  }
  // A saved place, product or logo is no person.
  const scene = (video.referencePhotos ?? []).filter((_, i) => !video.elementMap?.some((e) => e.photos.includes(i + 1)))
  const all = [video.startFrame, video.endFrame, ...scene].filter((f): f is ChatVideoFrame => !!f)
  if (!all.length) return null
  return {
    ...(all.every((f) => f.n) ? {} : { photos: all.map(framePhoto).filter((p): p is ComposerPhoto => !!p) }),
    text: intl.formatMessage(
      { id: "ai_video.choice.redraw_person", defaultMessage: "Draw the person from {photos} as a character on Seedream 5.5: a new one with the same look, from a description in words." },
      { photos: named(all, intl) },
    ),
  }
}

/** A made video's Write a post (no post in the chat yet, as the image card's): the words naming the clip, or the clip itself. */
export function videoWritePostFill(video: ChatVideoCard, file: ChatPhoto, intl: IntlShape): ComposerFill {
  return video.videoN
    ? { text: intl.formatMessage({ id: "chat.video.write_post_turn", defaultMessage: "Write a post for Video {n}" }, { n: video.videoN }) }
    : { photos: [{ kind: "chat_photo", photo: file }], text: intl.formatMessage({ id: "chat.video.write_post_this_turn", defaultMessage: "Write a post for this video" }) }
}

/**
 * An image's Make a video: the image attached as the start photo, the Video pill on, and the words begun — "Create a
 * video: " for the user to finish with what happens (an empty box "…"; before that
 * "Make a video from Photo 3:" told nothing the attached photo did not). Whatever is typed is replaced.
 */
export function photoVideoFill(photo: ChatPhoto, intl: IntlShape): ComposerFill {
  return {
    photos: [{ kind: "chat_photo", photo }],
    text: intl.formatMessage({ id: "chat.image.make_video_text", defaultMessage: "Create a video: " }),
    videoOn: true,
  }
}

/**
 * A video's Change ("…"):
 * the clip attached and the Video pill on a changer that takes it; the box is left for the words.
 */
export function changeVideoFill(photo: ChatPhoto, seconds: number | null): ComposerFill {
  return { photos: [{ kind: "chat_photo", photo }], videoChange: { seconds } }
}

/**
 * Regenerate: "Regenerate Video N: " in the composer for their notes, never sent; the Video pill takes
 * the clip's own model and settings, so the new take is on what made it (a model the catalogue no longer has: the
 * pill as it is).
 */
export function regenerateVideoFill(video: ChatVideoCard, catalogue: AiVideoModels | null, intl: IntlShape): ComposerFill {
  const text = intl.formatMessage({ id: "chat.video.regenerate_turn", defaultMessage: "Regenerate Video {n}: " }, { n: video.videoN })
  const model = catalogue?.models.find((m) => m.id === video.model)
  if (!model) return { text, videoOn: true }
  return {
    text,
    videoOn: true,
    video: {
      model: model.id,
      choice: choiceFor(model, { aspect: video.aspect, duration: video.durationS, resolution: video.resolution, sound: video.sound }),
    },
  }
}
