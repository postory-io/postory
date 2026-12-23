"use client"

import { useCallback, useEffect, useState } from "react"

import { useChatAttachments, type AttachmentItem } from "@/components/chat/attachments/useChatAttachments"
import type { AiVideoFrameRef, AiVideoModel, AiVideoModels, AiVideoReferenceRef } from "@/services/aiVideos"
import type { components } from "@/types/api.generated"

import { readVideoPick, rememberVideoPick, type AiVideoPick } from "@/lib/aiVideoMemory"
import { saveModel } from "@/lib/savedModels"
import { subscriptionProviderOf } from "@/lib/localAi"

import { currentVideoModel } from "./aiVideoText"

/** A photo already stored somewhere: a library file, a chat photo or a post's image. */
export interface AiVideoPickedPhoto {
  ref: AiVideoFrameRef
  url: string | null
}

/** One video's settings. */
export interface AiVideoChoice {
  aspect: string
  duration: number
  resolution: string
  sound: boolean
}

/** Where the dialog was opened from (`ai_video_opened`). */
export type AiVideoSource = NonNullable<components["schemas"]["GenerateVideoRequest"]["source"]>

/** What the dialog opens with: a chat card's Options…, a result's Edit settings. */
export interface AiVideoPrefill {
  prompt?: string
  model?: string | null
  aspect?: string | null
  duration?: number | null
  resolution?: string | null
  sound?: boolean | null
  startPhoto?: AiVideoPickedPhoto | null
  endPhoto?: AiVideoPickedPhoto | null
  /** The reference videos (a result's Edit settings: what made it): up to the model's `max_reference_videos`. */
  references?: AiVideoReference[] | null
  /** Photos of what appears in the clip (a logo, a product), never its frames. */
  referencePhotos?: AiVideoPickedPhoto[] | null
  /** The audio the clip moves to (a beat, a voice): up to the model's `max_reference_audios`. */
  referenceAudios?: AiVideoReferenceAudio[] | null
  /** A post's video the new one takes the place of (Regenerate). */
  replaceMediaId?: string | null
  /** The video this clip continues from its end, one video in parts: a tile's Continue video. */
  continueVideo?: AiVideoReference | null
  source?: AiVideoSource
}

const RESOLUTION_ORDER = ["480p", "720p", "1080p"]

/** The model's value nearest `wanted` among `options` (a tie: the larger). */
function nearest(options: number[], wanted: number): number {
  return options.reduce((best, v) => {
    const d = Math.abs(v - wanted)
    const bd = Math.abs(best - wanted)
    return d < bd || (d === bd && v > best) ? v : best
  }, options[0])
}

/**
 * The choice a model makes of what was asked: each setting it takes as it is, the rest
 * its nearest (a length, a quality) or its default (a shape); sound always on where the
 * model has no off.
 */
export function choiceFor(model: AiVideoModel, wanted: Partial<AiVideoChoice>): AiVideoChoice {
  const aspect = wanted.aspect && model.aspects.includes(wanted.aspect) ? wanted.aspect : model.defaults.aspect
  const durations = model.ui_durations.length ? model.ui_durations : model.durations
  // A length the model takes stays as asked (an example's 12 s on Seedance, priced as such) though the menu lacks it.
  const duration = wanted.duration == null ? model.defaults.duration
    : model.durations.includes(wanted.duration) ? wanted.duration : nearest(durations, wanted.duration)
  let resolution = model.defaults.resolution
  if (wanted.resolution && model.resolutions.includes(wanted.resolution)) resolution = wanted.resolution
  else if (wanted.resolution && RESOLUTION_ORDER.includes(wanted.resolution)) {
    const at = RESOLUTION_ORDER.indexOf(wanted.resolution)
    const ranks = model.resolutions.map((r) => RESOLUTION_ORDER.indexOf(r)).filter((r) => r >= 0)
    if (ranks.length) resolution = RESOLUTION_ORDER[nearest(ranks, at)]
  }
  const sound = model.sound === "always" ? true : wanted.sound ?? model.defaults.sound
  return { aspect, duration, resolution, sound }
}

/**
 * The most one video with this model and choice costs, a start photo counted; null when the matrix lacks it.
 * `referenceSeconds`: a reference video's length — Seedance bills the clip and the reference together at one
 * rate, so the catalogue's `reference_prices` is keyed by the clip's seconds plus the reference's whole seconds.
 */
export function aiVideoPrice(model: AiVideoModel, choice: AiVideoChoice, withPhoto: boolean, referenceSeconds = 0): number | null {
  const key = model.sound === "always" || choice.sound ? "on" : "off"
  const at = (m: AiVideoModel["prices"] | null | undefined) => m?.[choice.resolution]?.[choice.aspect]?.[String(choice.duration)]?.[key]
  const photo = withPhoto ? at(model.photo_extra) ?? 0 : 0
  if (referenceSeconds > 0) {
    const total = choice.duration + Math.ceil(referenceSeconds - 1e-9)
    const withReference = model.reference_prices?.[choice.resolution]?.[choice.aspect]?.[String(total)]
    return withReference == null ? null : withReference + photo
  }
  const base = at(model.prices)
  if (base == null) return null
  return base + photo
}

/** The least and the most a video with this model costs (no photo), over the dialog's choices: "45–390 credits". */
export function aiVideoPriceRange(model: AiVideoModel): [number, number] | null {
  let least: number | null = null
  let most = 0
  const durations = model.ui_durations.length ? model.ui_durations : model.durations
  const sounds = model.sound === "always" ? [true] : [true, false]
  for (const resolution of model.resolutions)
    for (const aspect of model.aspects)
      for (const duration of durations)
        for (const sound of sounds) {
          const p = aiVideoPrice(model, { aspect, duration, resolution, sound }, false)
          if (p == null) continue
          if (least === null || p < least) least = p
          if (p > most) most = p
        }
  return least === null ? null : [least, most]
}

/** The least a video with this model costs (no photo): "from N credits". */
export const aiVideoFromPrice = (model: AiVideoModel): number | null => aiVideoPriceRange(model)?.[0] ?? null

/** Whether the model takes an end photo. */
export const takesEndFrame = (model: AiVideoModel | null) => !!model?.frames.includes("last_frame")

/** Whether the model takes a reference video ("make it like this one"): the catalogue's `takes_reference_video`. */
export const takesReferenceVideo = (model: AiVideoModel | null) => !!model?.takes_reference_video

/** How long reference videos run together (seconds; an unknown length counts 0 — such a list has no price). */
export const referenceSeconds = (references: readonly { seconds: number | null }[]) =>
  references.reduce((sum, r) => sum + (r.seconds ?? 0), 0)

/** Reference videos as a request sends them (every one, never only the first). */
export const referenceRefs = (references: readonly AiVideoReference[]): AiVideoReferenceRef[] =>
  references.map((r) => ({ kind: r.kind ?? "library", id: r.id }))

/** Whether the model can take one more reference video beside these: its count and its seconds together. */
export const referenceRoom = (model: AiVideoModel | null, references: readonly { seconds: number | null }[]) =>
  takesReferenceVideo(model) && references.length < (model?.max_reference_videos ?? 0)
  && referenceSeconds(references) < (model?.max_reference_seconds ?? 0)

/** Whether the model follows reference audio (a beat, a voice): the catalogue's `takes_reference_audio`. */
export const takesReferenceAudio = (model: AiVideoModel | null) => !!model?.takes_reference_audio && (model?.max_reference_audios ?? 0) > 0

/** Whether the model puts a photo into the clip (a logo, a product): the catalogue's `takes_reference_photos`. */
export const takesReferencePhotos = (model: AiVideoModel | null) => !!model?.takes_reference_photos && (model?.max_reference_photos ?? 0) > 0

/** The chat composer's video settings: the Video pill holds them, its window hands them back. */
export interface AiVideoComposerValue {
  model: string
  choice: AiVideoChoice
  /** The message's reference videos (Seedance; the composer's "+" menu): the window prices them; unset, kept as they are. */
  references?: AiVideoReference[]
  /** The message's audio, the same way. */
  audios?: AiVideoReferenceAudio[]
}

/** A video picked as a reference: a library file (or, from a chat card, the chat video or post copy it names). */
export interface AiVideoReference {
  id: string
  /** Where it plays; null where the caller knows only its id (a chat card's). */
  url: string | null
  /** Its kind as a request names it; a library file when unset. */
  kind?: AiVideoReferenceRef["kind"]
  posterUrl?: string | null
  /** Its length, which the price counts; null when Media has none (the server refuses it). */
  seconds: number | null
}

/** A library audio picked as the reference audio (MP3 or WAV). */
export interface AiVideoReferenceAudio {
  id: string
  /** Where it plays; null where the caller knows only its id (a chat card's). */
  url: string | null
  name: string
  /** Its length; null when Media has none (the server refuses it). */
  seconds: number | null
}

/**
 * One photo slot (start or end): a stored photo picked (the library, a chat card's
 * photo) or one file from the device, uploaded as an unsent chat photo
 * (`useChatAttachments`, as the image dialog's) — the frame the request sends.
 */
function useFrameSlot(initial: AiVideoPickedPhoto | null | undefined) {
  const [picked, setPicked] = useState<AiVideoPickedPhoto | null>(initial ?? null)
  const uploads = useChatAttachments({ enabled: true })
  const item: AttachmentItem | null = uploads.items.at(-1) ?? null
  const { takeForSend, addFiles, remove } = uploads
  // A new photo takes the slot: the old upload leaves it, its file kept (a past Generate may have used it).
  const setFile = useCallback((file: File) => {
    takeForSend()
    setPicked(null)
    addFiles([file])
  }, [takeForSend, addFiles])
  const pick = useCallback((photo: AiVideoPickedPhoto | null) => {
    takeForSend()
    setPicked(photo)
  }, [takeForSend])
  /** The ×: an upload made here and used by nothing yet is deleted (as the image dialog's). */
  const clear = useCallback(() => {
    if (item) remove(item.key)
    setPicked(null)
  }, [item, remove])
  const ref: AiVideoFrameRef | null = picked?.ref
    ?? (item?.status === "ready" && item.photo ? { kind: "chat_photo", id: item.photo.id } : null)
  const url = picked?.url ?? (item && item.status !== "error" ? item.photo?.url ?? item.previewUrl : null)
  return {
    ref,
    url,
    picked,
    item,
    uploading: item?.status === "uploading",
    error: item?.status === "error" ? item : null,
    setFile,
    pick,
    clear,
    retry: () => { if (item) uploads.retry(item.key) },
  }
}

export type AiVideoFrameSlot = ReturnType<typeof useFrameSlot>

/** One reference photo as the bar shows it: a stored photo picked, or a device file uploading or uploaded. */
export interface AiVideoReferencePhotoTile {
  key: string
  url: string | null
  ref: AiVideoFrameRef | null
  uploading: boolean
  error: string | null
}

/**
 * The reference photos: photos of what appears in the clip — a logo, a product —
 * sent whole, never as its frames. Stored photos picked (the library, an Edit's) and device files
 * uploaded as unsent chat photos (`useChatAttachments`, as a frame's), in the order added.
 */
export function useReferencePhotos(initial: AiVideoPickedPhoto[] | null | undefined) {
  const [picked, setPicked] = useState<AiVideoPickedPhoto[]>(initial ?? [])
  const uploads = useChatAttachments({ enabled: true })
  const { addFiles, remove, takeForSend } = uploads
  const tiles: AiVideoReferencePhotoTile[] = [
    ...picked.map((p) => ({ key: `${p.ref.kind}:${p.ref.id}`, url: p.url, ref: p.ref, uploading: false, error: null })),
    ...uploads.items.map((item) => ({
      key: item.key,
      url: item.status !== "error" ? item.photo?.url ?? item.previewUrl : null,
      ref: item.status === "ready" && item.photo ? { kind: "chat_photo" as const, id: item.photo.id } : null,
      uploading: item.status === "uploading",
      error: item.status === "error" ? item.error ?? null : null,
    })),
  ]
  const photos: AiVideoPickedPhoto[] = tiles.flatMap((t) => (t.ref ? [{ ref: t.ref, url: t.url }] : []))
  const pick = useCallback((more: AiVideoPickedPhoto[]) => {
    setPicked((now) => [...now, ...more.filter((p) => !now.some((n) => n.ref.kind === p.ref.kind && n.ref.id === p.ref.id))])
  }, [])
  /** The ×: a picked photo leaves the list; an upload used by nothing yet is deleted (as a frame's). */
  const drop = useCallback((key: string) => {
    setPicked((now) => now.filter((p) => `${p.ref.kind}:${p.ref.id}` !== key))
    remove(key)
  }, [remove])
  /** Start again from `next`: the uploads leave the list, their files kept (a past Generate may have used them). */
  const reset = useCallback((next: AiVideoPickedPhoto[]) => {
    takeForSend()
    setPicked(next)
  }, [takeForSend])
  return {
    tiles, photos, pick, drop, reset,
    addFiles: (files: File[]) => addFiles(files),
    uploading: tiles.some((t) => t.uploading),
  }
}

export type AiVideoReferencePhotos = ReturnType<typeof useReferencePhotos>

/**
 * The Generate video dialog's form: the start and end photos, the words, the model
 * and its settings. A setting the user did not pick comes from the last
 * Generate (`aiVideoMemory`), then the model's defaults; each is the model's nearest
 * when the model lacks it. `pickOnly` (the composer's Video settings): no model
 * until the user picks one — never the last Generate's or the default.
 */
export function useAiVideoForm(catalogue: AiVideoModels | null, prefill: AiVideoPrefill | null | undefined, { pickOnly = false }: { pickOnly?: boolean } = {}) {
  const [prompt, setPrompt] = useState(prefill?.prompt ?? "")
  const [model, setModelPick] = useState<string | null>(prefill?.model ?? null)
  const [wanted, setWanted] = useState<Partial<AiVideoChoice>>({
    ...(prefill?.aspect ? { aspect: prefill.aspect } : {}),
    ...(prefill?.duration ? { duration: prefill.duration } : {}),
    ...(prefill?.resolution ? { resolution: prefill.resolution } : {}),
    ...(prefill?.sound != null ? { sound: prefill.sound } : {}),
  })
  const [replaceMediaId, setReplaceMediaId] = useState<string | null>(prefill?.replaceMediaId ?? null)
  const [lastPick, setLastPick] = useState<AiVideoPick | null>(null)
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a one-time read of the browser's storage
    setLastPick(readVideoPick())
  }, [])
  const start = useFrameSlot(prefill?.startPhoto)
  const end = useFrameSlot(prefill?.endPhoto)

  const models = catalogue?.models ?? []
  // A local subscription's model stays the choice while the list lacks it (its provider off): held and
  // shown unavailable, never swapped for a paid model; Generate waits until the user picks another. A retired model
  // (an old video's, the last Generate's) is its replacement, said (`retiredFrom`) and priced as it.
  const listed = (id: string | null | undefined) => !!id && (subscriptionProviderOf(id) !== null || models.some((m) => m.id === id))
  const known = (id: string | null | undefined) => (listed(id) ? id as string : currentVideoModel(id, catalogue)?.model.id ?? null)
  // "" is a model cleared by hand (a click on the chosen one): none, never the last Generate's or the default.
  const named = pickOnly || model === "" || known(model) ? model : known(lastPick?.model) ? lastPick?.model ?? null : null
  const modelId = !catalogue ? null : known(named) ?? (pickOnly || model === "" ? null : catalogue.default_model ?? null)
  /** The retired model the choice named (an old video's, the last Generate's), made with `modelId` now: its old name. */
  const retiredFrom = catalogue && named && !listed(named) ? currentVideoModel(named, catalogue)?.retiredFrom ?? null : null
  const pickedModel = models.find((m) => m.id === modelId) ?? null
  /** The held subscription model the list no longer has (its provider off), else null. */
  const heldSubscription = modelId && !pickedModel ? modelId : null
  const fromMemory: Partial<AiVideoChoice> = {
    ...(lastPick?.aspect ? { aspect: lastPick.aspect } : {}),
    ...(lastPick?.duration ? { duration: lastPick.duration } : {}),
    ...(lastPick?.resolution ? { resolution: lastPick.resolution } : {}),
    ...(lastPick?.sound != null ? { sound: lastPick.sound } : {}),
  }
  const choice = pickedModel ? choiceFor(pickedModel, { ...fromMemory, ...wanted }) : null

  const takesEnd = takesEndFrame(pickedModel)
  const startRef = start.ref
  const endRef = takesEnd ? end.ref : null
  const [references, setReferences] = useState<AiVideoReference[]>(prefill?.references ?? [])
  const takesReference = takesReferenceVideo(pickedModel)
  const [continueVideo, setContinueVideo] = useState<AiVideoReference | null>(prefill?.continueVideo ?? null)
  // How the model continues it (its card's `continues_by`): `reference` extends it as reference video 1, `frame`
  // starts on its last frame; null: none asked, or a model that can do neither.
  const continuesBy: "reference" | "frame" | null = !continueVideo || !pickedModel ? null : pickedModel.continues_by ?? null
  // A model that takes no reference video sends none (its tiles hide; kept for a switch back). A continued clip
  // extended by reference is the first of them: shown, priced by its length.
  const usedReferences = takesReference
    ? (continueVideo ? [continueVideo, ...references.filter((r) => r.id !== continueVideo.id)] : references)
    : []
  const maxReferences = takesReference ? pickedModel?.max_reference_videos ?? 0 : 0
  /** Videos picked from the library join the ones there (each once); one is taken off by its id. */
  const addReferences = (more: AiVideoReference[]) =>
    setReferences((now) => [...now, ...more.filter((r) => !now.some((n) => n.id === r.id))])
  const removeReference = (id: string) => {
    if (continueVideo?.id === id) setContinueVideo(null)  // the continued clip's chip: no continuation then
    setReferences((now) => now.filter((r) => r.id !== id))
  }
  const referencePhotos = useReferencePhotos(prefill?.referencePhotos)
  const resetReferencePhotos = referencePhotos.reset
  const takesPhotos = takesReferencePhotos(pickedModel)
  const maxReferencePhotos = takesPhotos ? pickedModel?.max_reference_photos ?? 0 : 0
  // A model that can't put a photo into the clip sends none: the bar says they are left out (kept for a switch back).
  const usedReferencePhotos = takesPhotos ? referencePhotos.photos.slice(0, maxReferencePhotos) : []
  const referencePhotosLeftOut = !takesPhotos && referencePhotos.tiles.length > 0
  const [referenceAudios, setReferenceAudios] = useState<AiVideoReferenceAudio[]>(prefill?.referenceAudios ?? [])
  const takesAudio = takesReferenceAudio(pickedModel)
  const maxReferenceAudios = takesAudio ? pickedModel?.max_reference_audios ?? 0 : 0
  // A model that takes no audio sends none (its tiles hide, as a reference video's; kept for a switch back).
  const usedReferenceAudios = takesAudio ? referenceAudios : []
  const referenceAudioLeftOut = !takesAudio && referenceAudios.length > 0
  /** Audio picked from the library joins the ones there (each once); one is taken off by its id. */
  const addReferenceAudios = (more: AiVideoReferenceAudio[]) =>
    setReferenceAudios((now) => [...now, ...more.filter((a) => !now.some((b) => b.id === a.id))])
  const removeReferenceAudio = (id: string) => setReferenceAudios((now) => now.filter((a) => a.id !== id))
  /**
   * What this video costs with a model, everything it would take of the form counted: its start photo (`photo`), a
   * continuation, the reference videos it follows. A reference whose length Media does not know cannot be priced: no
   * price, so no Generate. All of them are billed.
   */
  const priceOn = (m: AiVideoModel, at: AiVideoChoice, photo = !!startRef): number | null => {
    const used = takesReferenceVideo(m)
      ? (continueVideo ? [continueVideo, ...references.filter((r) => r.id !== continueVideo.id)] : references) : []
    if (used.some((r) => r.seconds == null)) return null
    return aiVideoPrice(m, at, photo || (!!continueVideo && m.continues_by === "frame"), referenceSeconds(used))
  }
  const price = pickedModel && choice ? priceOn(pickedModel, choice) : null
  /** What the reference videos add to that price (none: 0). */
  const referencesAdd = (photo = !!startRef): number => {
    if (!pickedModel || !choice || !usedReferences.length) return 0
    const withThem = priceOn(pickedModel, choice, photo)
    const without = aiVideoPrice(pickedModel, choice, photo)
    return withThem === null || without === null ? 0 : Math.max(0, withThem - without)
  }

  /** The user chose the model here: it is theirs from the Generate on; one a video was made with, or the default, is not. */
  const [modelPicked, setModelPicked] = useState(false)
  const setModel = useCallback((id: string) => {
    setModelPick(id)
    setModelPicked(!!id)
  }, [])

  /** No model picked (a click on the chosen one clears it). */
  const clearModel = useCallback(() => setModelPick(""), [])

  /** Videos and audio the bar's "+" is uploading from the device: Generate waits for them. */
  const [fileUploads, setFileUploads] = useState(0)
  const trackUpload = useCallback((delta: 1 | -1) => setFileUploads((n) => Math.max(0, n + delta)), [])

  /**
   * The start and end photos become reference photos (the bar's one "+"): a reference video, audio
   * or a third photo puts the clip in reference mode, where a frame would drop them all.
   */
  const framesToReferences = () => {
    const moved = [start, end].flatMap((slot) => (slot.ref ? [{ ref: slot.ref, url: slot.url }] : []))
    if (!moved.length) return 0
    referencePhotos.pick(moved)
    if (start.ref) start.pick(null)
    if (end.ref) end.pick(null)
    return moved.length
  }

  const set = useCallback(<K extends keyof AiVideoChoice>(key: K, value: AiVideoChoice[K]) => {
    setWanted((w) => ({ ...w, [key]: value }))
  }, [])

  /** Start again from `next` (a result's Edit settings & regenerate). */
  const load = useCallback((next: AiVideoPrefill) => {
    setPrompt(next.prompt ?? "")
    setModelPick(next.model ?? null)
    setModelPicked(false)
    setWanted({
      ...(next.aspect ? { aspect: next.aspect } : {}),
      ...(next.duration ? { duration: next.duration } : {}),
      ...(next.resolution ? { resolution: next.resolution } : {}),
      ...(next.sound != null ? { sound: next.sound } : {}),
    })
    start.pick(next.startPhoto ?? null)
    end.pick(next.endPhoto ?? null)
    setReferences(next.references ?? [])
    resetReferencePhotos(next.referencePhotos ?? [])
    setReferenceAudios(next.referenceAudios ?? [])
    setReplaceMediaId(next.replaceMediaId ?? null)
    setContinueVideo(next.continueVideo ?? null)
  }, [start, end, setReferences, resetReferencePhotos, setReferenceAudios])

  /** The settings a Generate used, and the model when the user chose it, are what the next dialog starts with. */
  const remember = useCallback((usedModel: string, used: AiVideoChoice) => {
    const pick = { model: modelPicked ? usedModel : readVideoPick().model, ...used }
    rememberVideoPick(pick)
    if (modelPicked) void saveModel("video", usedModel)
    setLastPick(pick)
  }, [modelPicked])

  const trimmed = prompt.trim()
  /**
   * A start or end photo with a reference video or photos: the model keeps the frame and drops the references,
   * so the two never go together — the user removes one.
   */
  const frameWithReferences = (!!startRef || !!endRef) && (usedReferences.length > 0 || usedReferencePhotos.length > 0 || usedReferenceAudios.length > 0)
  /** A continuation by frame starts on the clip's last frame: no start photo of the user's, no references (its own line). */
  const continueWithFrame = continuesBy === "frame"
    && (!!startRef || usedReferences.length > 0 || usedReferencePhotos.length > 0 || usedReferenceAudios.length > 0)
  /** Why Generate is off now, if it is (a missing prompt or photo; an upload running; a frame with references). */
  const missing: "prompt" | "uploading" | "model" | "continue_with_frame" | "frame_with_references" | null = !pickedModel || !choice || price === null
    || (!!continueVideo && continuesBy === null)
    ? "model"
    : start.uploading || end.uploading || (takesPhotos && referencePhotos.uploading) || fileUploads > 0
      ? "uploading"
      : continueWithFrame
        ? "continue_with_frame"
        : frameWithReferences
        ? "frame_with_references"
        : !trimmed
          ? "prompt"
          : null

  return {
    prompt, setPrompt, trimmed,
    modelId, pickedModel, heldSubscription, retiredFrom, setModel,
    clearModel, choice, set,
    start, end, startRef, endRef, takesEnd,
    /** A start photo's end photo the model takes none of (kept for a switch back, never sent). */
    endLeftOut: !takesEnd && !!end.ref,
    references: usedReferences, addReferences, removeReference, takesReference, maxReferences,
    /** Every reference video held, on any model (the composer's settings window hands them back to the pill). */
    keptReferences: references,
    referencePhotos, usedReferencePhotos, takesReferencePhotos: takesPhotos, maxReferencePhotos, referencePhotosLeftOut,
    /** Reference photos past the model's `max_reference_photos`, left out (kept for a switch back). */
    referencePhotosOver: takesPhotos ? Math.max(0, referencePhotos.photos.length - maxReferencePhotos) : 0,
    /** Reference videos held that this model follows none of (kept for a switch back). */
    referencesLeftOut: !takesReference && references.length > 0,
    referenceAudios: usedReferenceAudios, addReferenceAudios, removeReferenceAudio, takesReferenceAudio: takesAudio,
    maxReferenceAudios, referenceAudioLeftOut,
    /** Every audio held, on any model (the composer's settings window hands them back to the pill). */
    keptReferenceAudios: referenceAudios,
    replaceMediaId, setReplaceMediaId, load, remember, price, priceOn, referencesAdd, missing,
    continueVideo, continuesBy, clearContinueVideo: () => setContinueVideo(null),
    trackUpload, framesToReferences,
  }
}

export type AiVideoFormController = ReturnType<typeof useAiVideoForm>
