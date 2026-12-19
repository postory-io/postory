import type { IntlShape } from "react-intl"

import type { ComposerFill, ComposerPhoto, VideoReplace } from "@/components/chat/imageMode/useComposerImageSettings"
import { currentVideoModel } from "@/components/media/aiVideoText"
import { promptWithSkills, type MediaAiDetail, type MediaAiInput } from "@/components/media/mediaAiEdit"
import { choiceFor, takesEndFrame, type AiVideoComposerValue } from "@/components/media/useAiVideoForm"
import { getAiVideoGeneration, type AiVideoGeneration, type AiVideoModel, type AiVideoModels } from "@/services/aiVideos"
import { getLibraryAsset } from "@/services/mediaLibrary"
import type { ChatVideoCard, ChatVideoFrame } from "@/types/session"

export interface VideoCardEdit {
  /** The composer's fill: the words, the start and end photos (in that order), the Video pill's settings. */
  fill: ComposerFill & { video: AiVideoComposerValue }
  /** Lines to say: an input gone, a template dropped, the reference and why it is none. */
  notes: string[]
}

/** What made it, read now: its generation (skills, the library file) and that file's inputs (each one's state). */
async function madeOf(video: ChatVideoCard): Promise<{ generation: AiVideoGeneration | null; ai: MediaAiDetail | null }> {
  const id = video.generation?.id
  const generation = id ? await getAiVideoGeneration(id).catch(() => null) : null
  const assetId = generation?.video?.asset_id ?? generation?.asset_id ?? null
  const ai = assetId ? (await getLibraryAsset(assetId).catch(() => null))?.ai ?? null : null
  return { generation, ai }
}

/** A frame as a composer photo: a chat photo as it is, a library file (a post's media: its library file) copied in. */
function framePhoto(frame: ChatVideoFrame, input: MediaAiInput | undefined, name: string): ComposerPhoto | null {
  if (input && !input.available) return null
  if (!input && !frame.url) return null
  if (frame.kind === "chat_photo") return { kind: "chat_photo", photo: { id: frame.id, url: input?.url ?? frame.url, ...(frame.n ? { n: frame.n } : {}) } }
  const assetId = frame.kind === "library" ? frame.id : input?.asset_id ?? null
  return assetId ? { kind: "library", assetId, url: input?.url ?? frame.url, name } : null
}

/** The names of the photos in the words: "Photo 2", else its place among the message's photos. */
function photoName(photo: ComposerPhoto, place: number, intl: IntlShape): string {
  const n = photo.kind === "chat_photo" ? photo.photo.n : undefined
  return n
    ? intl.formatMessage({ id: "media_edit.photo_n", defaultMessage: "Photo {n}" }, { n })
    : intl.formatMessage({ id: "media_edit.photo_place", defaultMessage: "{place, selectordinal, one {the #st photo} two {the #nd photo} few {the #rd photo} other {the #th photo}}" }, { place })
}

/** The clip itself as what the new one follows: made here, kept, on a model that follows a clip this long. */
function clipFile(video: ChatVideoCard, model: AiVideoModel): ComposerPhoto | null {
  if (!model.takes_reference_video || !video.videoN || !video.chatAttachmentId || !video.url) return null
  const seconds = video.durationSeconds ?? video.durationS
  if (seconds && model.max_reference_seconds && seconds > model.max_reference_seconds) return null
  return { kind: "chat_photo", photo: { id: video.chatAttachmentId, n: video.videoN, url: video.url, video: true, seconds } }
}

/**
 * A chat video's Edit ("redo it with tweaks"): the composer as it was
 * asked, every file in sight — the same words (with the skills they picked) and the files it was made from in
 * the strip: its start and end photos, named in the words only when it ends on one, and the photos of what is in
 * it; on a model that follows a clip (Seedance), the clip itself and its words ("like Video N"), its frames left
 * (a frame drops a reference there). The Video pill on the model it is made with now (a retired one's replacement,
 * said in the notes with what it can't take ), its length, shape, resolution, sound and template. The send is the user's, a costly model's offer still
 * checked before it starts.
 */
export async function videoCardEdit(video: ChatVideoCard, catalogue: AiVideoModels | null, intl: IntlShape): Promise<VideoCardEdit | null> {
  const { generation, ai } = await madeOf(video)
  const models = catalogue?.models ?? []
  const wanted = ai?.current_model_id ?? video.model
  // A retired model (the video's own, or the file's) is its replacement, said; an unknown one the default.
  const now = currentVideoModel(wanted, catalogue) ?? currentVideoModel(video.model, catalogue)
  const model = now?.model ?? models.find((m) => m.id === catalogue?.default_model) ?? null
  if (!model) return null
  const retiredFrom = now?.retiredFrom ?? (wanted !== video.model ? currentVideoModel(video.model, catalogue)?.retiredFrom : null) ?? null
  const notes: string[] = []
  if (retiredFrom) {
    notes.push(intl.formatMessage(
      { id: "ai_video.retired_switched", defaultMessage: "{old} is no longer offered, so this video is set to {model}." },
      { old: retiredFrom, model: model.label },
    ))
  }
  const inputs = ai?.inputs ?? []
  const gone = inputs.filter((input) => !input.available).length
  if (gone > 0) {
    notes.push(intl.formatMessage(
      { id: "media_edit.inputs_gone", defaultMessage: "{count, plural, one {# file it was made from is gone and was left out.} other {# files it was made from are gone and were left out.}}" },
      { count: gone },
    ))
  }
  const start = video.startFrame
    ? framePhoto(video.startFrame, inputs.find((i) => i.role === "start"), intl.formatMessage({ id: "media_edit.input_start", defaultMessage: "Start photo" }))
    : null
  // The message's photos are the frames in order: an end photo goes only behind its start, on a model that takes one.
  const end = start && video.endFrame && takesEndFrame(model)
    ? framePhoto(video.endFrame, inputs.find((i) => i.role === "end"), intl.formatMessage({ id: "media_edit.input_end", defaultMessage: "End photo" }))
    : null
  // The photos of what is in it (a logo) go back too, after the frames: the words say what each is for.
  const referenceInputs = inputs.filter((i) => i.role === "reference_photo")
  // Only as many as the model takes (a retired model's replacement may take fewer, or none): the rest said.
  const takenPhotos = model.takes_reference_photos ? (video.referencePhotos ?? []).slice(0, model.max_reference_photos) : []
  const droppedPhotos = (video.referencePhotos ?? []).length - takenPhotos.length
  if (droppedPhotos > 0) {
    notes.push(intl.formatMessage(
      { id: "ai_video.retired_photos_left_out", defaultMessage: "{model} takes {max, plural, =0 {no reference photos} one {at most # reference photo} other {at most # reference photos}}, so {count, plural, one {# is} other {# are}} left out." },
      { model: model.label, max: takenPhotos.length, count: droppedPhotos },
    ))
  }
  if (start && video.endFrame && !takesEndFrame(model)) {
    notes.push(intl.formatMessage({ id: "ai_video.end_photo_left_out", defaultMessage: "{model} takes no end photo, so it is left out." }, { model: model.label }))
  }
  const referencePhotos = takenPhotos.map((frame, i) => framePhoto(
    frame, referenceInputs.find((input) => input.id === frame.id) ?? referenceInputs[i],
    intl.formatMessage({ id: "media_edit.input_reference_photo", defaultMessage: "Reference photo" }),
  ))
  const words = promptWithSkills((generation?.prompt || video.prompt || "").trim(), generation?.skills)
  // A post's video: the new clip takes its place on that post, as Regenerate did.
  const placement = video.target === "post"
    ? video.placedOn.find((p) => p.sessionPostId === video.sessionPostId && p.mediaId) ?? video.placedOn.find((p) => p.mediaId)
    : null
  const videoReplace: VideoReplace | null = placement?.mediaId ? { sessionPostId: placement.sessionPostId, mediaId: placement.mediaId } : null
  const clip = clipFile(video, model)
  const scene = referencePhotos.filter((p): p is ComposerPhoto => !!p)
  const photos = clip ? [clip, ...scene] : [start, end, ...scene].filter((p): p is ComposerPhoto => !!p)
  const text = clip
    ? intl.formatMessage({ id: "media_edit.chat_text_like", defaultMessage: "Make a video like Video {n}: {prompt}" }, { n: video.videoN, prompt: words })
    : start && end
      ? intl.formatMessage(
        { id: "media_edit.chat_text_frames", defaultMessage: "Make a video that starts on {start} and ends on {end}: {prompt}" },
        { start: photoName(start, 1, intl), end: photoName(end, 2, intl), prompt: words },
      )
      : intl.formatMessage({ id: "media_edit.chat_text", defaultMessage: "Make a video: {prompt}" }, { prompt: words })
  return {
    fill: {
      text,
      photos,
      video: {
        model: model.id,
        choice: choiceFor(model, { aspect: video.aspect, duration: video.durationS, resolution: video.resolution, sound: video.sound }),
      },
      ...(videoReplace ? { videoReplace } : {}),
    },
    notes,
  }
}
