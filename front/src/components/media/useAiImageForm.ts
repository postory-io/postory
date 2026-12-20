"use client"

import type { ImageTurnRequest } from "@/types/session"

import { useCallback, useEffect, useMemo, useState } from "react"

import { useComposerElements } from "@/components/elements/useComposerElements"
import { useElementImages } from "@/components/elements/useElementImages"
import { isFileOf } from "@/components/elements/elementReferences"
import { elementTokens } from "@/components/elements/elementTokens"
import type { ElementFile } from "@/types/elements"

import { saveModel } from "@/lib/savedModels"
import { useChatAttachments, type AttachmentItem } from "@/components/chat/attachments/useChatAttachments"
import { MATCH_ASPECT, type AiImageModel, type AiImageModels, type AiImageReference, type AiImageResolution } from "@/services/aiImages"

import type { AiImageSource } from "./aiImageAnalytics"
import { readLastPick, rememberPick } from "./aiImageMemory"
import { isSubscriptionImageModel, useImageDefault } from "./imageModelSections"

/** Input photos one generation takes when the models have not loaded yet (every model takes 3). */
export const DEFAULT_MAX_PHOTOS = 3

/** An input photo already stored somewhere: a chat photo or a post's image. */
export interface AiImagePickedPhoto {
  ref: AiImageReference
  url: string | null
  /** A chat photo's number ("Photo 3"). */
  n?: number | null
  /** A board post's image (an offer card's photos): that post's number on the board. */
  post?: number | null
  /** A post's image: its library copy, the base a replay starts from once a new image took its place. */
  assetId?: string | null
}

/** One tile of the dialog's input photos, in the order they were added: a stored photo, or one added here. */
export type AiImagePhotoEntry =
  | { kind: "picked"; photo: AiImagePickedPhoto }
  | { kind: "upload"; item: AttachmentItem }

const pickedKey = (id: string) => `p:${id}`
const uploadKey = (key: string) => `u:${key}`

/** What the post dialog opens with: an Edit (this image as the photo, an empty "What to change?"). */
export interface AiImagePrefill {
  prompt?: string
  model?: string | null
  aspect?: string | null
  photos?: AiImagePickedPhoto[]
  /** An edit of an image: the prompt asks what to change. */
  editing?: boolean
  /** The media on the post the new image takes the place of. */
  replaceMediaId?: string | null
  /** Where the dialog was opened from (its `ai_image_opened` and the request's `source`). */
  source?: AiImageSource
}

/**
 * The tier a model draws for a pick: the picked one when the model has it, else the
 * model's default (a pick kept across a model that lacks it, as the server's cards do).
 */
export function resolutionFor(model: AiImageModel, picked: string | null | undefined): AiImageResolution | null {
  const tiers = model.resolutions ?? []
  return tiers.find((r) => r.id === picked) ?? tiers.find((r) => r.id === model.default_resolution) ?? null
}

/** The shape when nobody picked one; the server's `DEFAULT_ASPECT`. */
export const DEFAULT_ASPECT = "4:5"

/** The price one image with this model costs at most, with or without input photos, at a tier (none: its default). */
export function aiImagePrice(model: AiImageModel, withPhotos: boolean, resolution?: string | null): number {
  const tier = resolution ? resolutionFor(model, resolution) : null
  if (tier) return withPhotos ? tier.price_credits_with_photos : tier.price_credits
  return withPhotos ? model.price_credits_with_photos : model.price_credits
}

/** Facts from the resolved own/elements references, before Send takes the held image turn. */
export interface ImageReferenceFacts {
  referencesReady: boolean
  elementPhotos: boolean
}

/** A text-credit hold can be waived only for a known zero-price image request. */
export function knownFreeImageTurn(
  models: AiImageModels | null | undefined, turn: ImageTurnRequest | null | undefined,
  facts: ImageReferenceFacts | undefined,
): boolean {
  if (!turn || !facts?.referencesReady) return false
  const model = models?.models.find((entry) => entry.id === turn.model)
  if (!model || (turn.resolution && !model.resolutions?.some((tier) => tier.id === turn.resolution))) return false
  return aiImagePrice(model, turn.references.length > 0 || facts.elementPhotos, turn.resolution) === 0
}

/**
 * The post AI image dialog's form: the prompt, the input photos (ones
 * already stored — a chat photo, a post's image — and ones added here, uploaded as
 * unsent chat photos through `useChatAttachments`), the model and shape (the last
 * ones remembered; "Like the photo" by default once there is a photo). `load` starts
 * it again from a prefill.
 */
export function useAiImageForm(models: AiImageModels | null, prefill: AiImagePrefill | null | undefined, enabled = true) {
  const [prompt, setPrompt] = useState(prefill?.prompt ?? "")
  const elements = useComposerElements(enabled, { message: prompt, setMessage: setPrompt })
  const elementImages = useElementImages(prompt, elements)
  const elementBlocked = elementImages.checking || elementImages.unknown || (elementTokens(prompt).length > 0 && !elements.loaded)
  const [model, setModel] = useState<string | null>(prefill?.model ?? null)
  /** The user chose the model here: it is theirs from the Generate on; one an image was drawn with, or the default, is not. */
  const [modelPicked, setModelPicked] = useState(false)
  const pickModel = useCallback((id: string) => {
    setModel(id)
    setModelPicked(true)
  }, [])
  const [aspect, setAspect] = useState<string | null>(prefill?.aspect ?? null)
  const [picked, setPicked] = useState<AiImagePickedPhoto[]>(prefill?.photos ?? [])
  // The order the photos were added in, stored and uploaded alike (`pickedKey`, `uploadKey`):
  // the tiles show it and the request sends it, so "Like the photo" follows the first tile.
  const [order, setOrder] = useState<string[]>(() => (prefill?.photos ?? []).map((photo) => pickedKey(photo.ref.id)))
  const [editing, setEditing] = useState(!!prefill?.editing)
  const [replaceMediaId, setReplaceMediaId] = useState<string | null>(prefill?.replaceMediaId ?? null)
  const [lastPick, setLastPick] = useState<{ model: string | null; aspect: string | null }>({ model: null, aspect: null })
  // Read after mount: localStorage during render is a hydration mismatch (frontend.md).
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a one-time read of the browser's storage
    setLastPick(readLastPick())
  }, [])
  const uploads = useChatAttachments({ enabled: true })
  const { takeForSend } = uploads

  /** Start again from `next`: the photos added here leave the row (their files are kept). */
  const load = useCallback((next: AiImagePrefill) => {
    takeForSend()
    setPrompt(next.prompt ?? "")
    setModel(next.model ?? null)
    setModelPicked(false)
    setAspect(next.aspect ?? null)
    setPicked(next.photos ?? [])
    setOrder((next.photos ?? []).map((photo) => pickedKey(photo.ref.id)))
    setEditing(!!next.editing)
    setReplaceMediaId(next.replaceMediaId ?? null)
  }, [takeForSend])

  const defaultModel = useImageDefault(models)
  const known = (id: string | null) => (id && (isSubscriptionImageModel(id) || models?.models.some((m) => m.id === id)) ? id : null)
  const modelId = known(model) ?? known(lastPick.model) ?? defaultModel
  const pickedModel = models?.models.find((m) => m.id === modelId) ?? null
  const maxPhotos = pickedModel?.max_references ?? DEFAULT_MAX_PHOTOS

  const liveUploads = uploads.items.filter((item) => item.status !== "error")
  const ownPhotos = distinctOwnPhotos([
    ...picked,
    ...liveUploads.map((item) => ({ url: item.photo?.url ?? item.previewUrl, assetId: null })),
  ])
  const extraElementImages = distinctElementImages(ownPhotos, elementImages.images)
  const photoCount = ownPhotos.length + extraElementImages.length
  const room = Math.max(0, maxPhotos - photoCount)
  const aspects = models?.aspects ?? ["1:1", "4:5", "9:16", "16:9"]
  const plain = (a: string | null) => (a && aspects.includes(a) ? a : null)
  // With a photo the default is its shape; a "Like the photo" pick without one falls back.
  const shape = aspect === MATCH_ASPECT
    ? (photoCount > 0 ? MATCH_ASPECT : plain(lastPick.aspect) ?? DEFAULT_ASPECT)
    : plain(aspect) ?? (photoCount > 0 ? MATCH_ASPECT : plain(lastPick.aspect) ?? DEFAULT_ASPECT)

  // An upload not in `order` yet was added after the last pick: it goes at the end.
  const photos = useMemo<AiImagePhotoEntry[]>(() => {
    const byKey = new Map<string, AiImagePhotoEntry>([
      ...picked.map((photo): [string, AiImagePhotoEntry] => [pickedKey(photo.ref.id), { kind: "picked", photo }]),
      ...uploads.items.map((item): [string, AiImagePhotoEntry] => [uploadKey(item.key), { kind: "upload", item }]),
    ])
    const known = order.filter((key) => byKey.has(key))
    const later = [...byKey.keys()].filter((key) => !order.includes(key))
    return [...known, ...later].map((key) => byKey.get(key) as AiImagePhotoEntry)
  }, [picked, uploads.items, order])

  const references = useMemo<AiImageReference[]>(() => photos.flatMap((entry) => {
    if (entry.kind === "picked") return [entry.photo.ref]
    return entry.item.status === "ready" && entry.item.photo ? [{ kind: "chat_photo" as const, id: entry.item.photo.id }] : []
  }), [photos])

  const uploadItems = uploads.items
  /** Adds a stored photo when there is room; a full row refuses it (a chosen photo is never dropped). */
  const pick = useCallback((photo: AiImagePickedPhoto) => {
    if (room <= 0) return
    setPicked((prev) => (prev.some((p) => p.ref.id === photo.ref.id) ? prev : [...prev, photo]))
    // The uploads already shown stay before it: they were added first.
    setOrder((prev) => {
      const shown = uploadItems.map((item) => uploadKey(item.key)).filter((key) => !prev.includes(key))
      const key = pickedKey(photo.ref.id)
      return [...prev, ...shown, ...(prev.includes(key) ? [] : [key])]
    })
  }, [uploadItems, room])
  const unpick = useCallback((id: string) => {
    setPicked((prev) => prev.filter((p) => p.ref.id !== id))
    setOrder((prev) => prev.filter((key) => key !== pickedKey(id)))
  }, [])

  /** The shape a Generate used, and the model when the user chose it, are what the next dialog starts with. */
  const remember = useCallback((usedModel: string, usedAspect: string) => {
    rememberPick(modelPicked ? usedModel : null, usedAspect)
    if (modelPicked) void saveModel("image", usedModel)
    setLastPick(readLastPick())
  }, [modelPicked])

  return {
    prompt, setPrompt, elements, elementImages, elementBlocked, extraElementImages, ownPhotos, modelId, setModel: pickModel, pickedModel, shape, setAspect, picked, photos, pick, unpick, uploads,
    photoCount, room, maxPhotos, references, editing, load, remember,
    /** The media on the post the new image takes the place of (an Edit). */
    replaceMediaId,
    /** Something still uploads: Generate waits. */
    uploading: uploads.isUploading,
    price: pickedModel && !elementBlocked ? aiImagePrice(pickedModel, photoCount > 0) : null,
  }
}

/** Known copies of the same own file count once, matching the server's asset identity. */
export function distinctOwnPhotos<T extends { assetId?: string | null; url?: string | null }>(photos: readonly T[]): T[] {
  const canonicalUrl = (url: string | null | undefined) => url?.replace(/\.chat-safe(?:\.[^/?]+)?(?:\?.*)?$/, "")
  return photos.filter((photo, i) => !photos.slice(0, i).some((other) =>
    (!!photo.assetId && photo.assetId === other.assetId) || (!!photo.url && canonicalUrl(photo.url) === canonicalUrl(other.url))))
}

/** Elements files already among the explicit photos are sent only once by the server. */
export function distinctElementImages(
  own: readonly { assetId?: string | null; url?: string | null }[],
  images: readonly ElementFile[],
): ElementFile[] {
  return images.filter((image) => !own.some((photo) => photo.assetId === image.assetId || isFileOf(photo.url, image)))
}

export type AiImageFormController = ReturnType<typeof useAiImageForm>
