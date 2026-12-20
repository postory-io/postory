"use client"

import { isSubscriptionImageModel, useImageDefault } from "@/components/media/imageModelSections"

import { useCallback, useEffect, useMemo, useState } from "react"

import { captureAiImageOpened, type AiImageSource } from "@/components/media/aiImageAnalytics"
import { readLastPick, rememberPick, type AiImagePick } from "@/components/media/aiImageMemory"
import { useAiImageModels } from "@/components/media/useAiImageModels"
import { DEFAULT_ASPECT, resolutionFor } from "@/components/media/useAiImageForm"
import type { AiVideoComposerValue } from "@/components/media/useAiVideoForm"
import { onSavedModels, saveModel } from "@/lib/savedModels"
import { MATCH_ASPECT } from "@/services/aiImages"
import type { ModelOption } from "@/types/reference"
import type { ChatPhoto, ImageDefaults, ImageTurnRequest, ImageTurnTarget, SessionPost } from "@/types/session"

import { liveTarget } from "./imageWhere"

const DEFAULT_ASPECTS = ["1:1", "4:5", "9:16", "16:9"]

/** A photo put in the composer's strip from outside it: one of the chat's, or a library copy (a post's image). */
export type ComposerPhoto =
  | { kind: "chat_photo"; photo: ChatPhoto }
  | { kind: "library"; assetId: string; url: string | null; name: string }

/**
 * A post's Recreate left in the composer (a post card's Recreate…, the quick action): the
 * post it replaces, none for every post on the board. Its model, when one was picked, is
 * already the composer's.
 */
export interface RecreateTurn {
  postId: string | null
  /** Several ticked posts: its words go as a plain message the agent reads, never intent "recreate"
   * (that intent with no single post selected replaces the whole board). */
  several?: boolean
  /** "Recreate with <model>": the turn runs on it once; the chat keeps its own model. */
  model?: ModelOption
}

/** What a card puts in the composer: a result's Edit, Regenerate or Write a post, a post card's Generate image, Edit with AI or Recreate…. */
export interface ComposerFill {
  /** Where the image ask opened from (`ai_image_opened`); none for a fill that asks for no image (Write a post). */
  source?: AiImageSource
  /** Photos for the strip (an edit's image). */
  photos?: ComposerPhoto[]
  /** Words for the composer (a post card's "Create an image for post N"). */
  text?: string
  /** An edit of an image: its photo is the one the message changes (`edit_photo_id`), and the placeholder asks what should change. */
  editing?: boolean
  /** A post card's Edit with AI: the post's media the new image takes the place of, while the edited photo is in the strip. */
  replaceMediaId?: string
  /** The card's own image turn (Regenerate): a send of these words and photos, unchanged, is exactly it. */
  turn?: ImageTurnRequest
  /** A post card's Recreate…: these words sent unchanged are that Recreate (intent "recreate"). */
  recreate?: RecreateTurn
  /** A chat video's Edit: the Video pill's settings, and the strip holds only its photos (the frames, in order). */
  video?: AiVideoComposerValue
  /** A post video's Edit: the board post and its video the new clip takes the place of (the swap Regenerate made). */
  videoReplace?: VideoReplace
  /** An image's Make a video: the Video pill on — its model kept, else the default one (no model: the agent asks for one). */
  videoOn?: boolean
  /** A video's Change: the Video pill takes the changer for a clip this long (`photos` holds the clip);
   * the words, typed in the box, say what to change. */
  videoChange?: { seconds: number | null }
  /** "Use this example": how it was made, for this chat only and never remembered — the Video pill's
   * settings (null: no video, the remembered pick not this chat's) and the image settings it was drawn with. */
  example?: { video: AiVideoComposerValue | null; videoTool?: string; image: { model?: string | null; aspect?: string | null; resolution?: string | null } | null }
  /** The next example's files. An empty list clears just the previous example. */
  exampleFiles?: File[]
}

/** A post video's Edit: where the new clip goes and the video it replaces there. */
export interface VideoReplace {
  sessionPostId: string
  mediaId: string
}

/** A card's turn held by the composer while its words are there (`ComposerFill.turn` or `.recreate`). */
export interface ComposerTurn {
  text: string
  photoIds: string[]
  turn?: ImageTurnRequest
  recreate?: RecreateTurn
}

/** What a fill holds for the composer's send: its turn, with the words and photos it was put there with. */
export function composerTurnOf(fill: Pick<ComposerFill, "text" | "photos" | "turn" | "recreate">): ComposerTurn | null {
  if (!fill.turn && !fill.recreate) return null
  const photoIds = (fill.photos ?? []).flatMap((p) => (p.kind === "chat_photo" ? [p.photo.id] : [p.assetId]))
  return { text: fill.text ?? "", photoIds, ...(fill.turn ? { turn: fill.turn } : {}), ...(fill.recreate ? { recreate: fill.recreate } : {}) }
}

/**
 * The card's turn a send carries: only while its words and photos are the ones the card
 * put there. Edited words (or another photo) are an ordinary message.
 */
export function composerTurnFor(held: ComposerTurn | null, message: string, photoIds: readonly string[]): ComposerTurn | null {
  if (!held || message.trim() !== held.text.trim()) return null
  const key = (ids: readonly string[]) => [...ids].sort().join(" ")
  return key(photoIds) === key(held.photoIds) ? held : null
}

interface ComposerImageSettingsOptions {
  /** Where the icon is (`ai_image_opened`); null: no ask is made from it, none is counted. */
  source: AiImageSource | null
  /** The chat's board ("Where"); none on the start page (the image goes to the new chat). */
  posts?: SessionPost[] | null
  /** The ticked posts (`boardSelection`): one is where an image goes by default; several keep it in the chat. */
  selectedPostIds?: readonly string[]
  /** Read the models (default on); off for an unverified user, whom the endpoint refuses. */
  enabled?: boolean
  /** The chat these settings serve: an example's settings (`ComposerFill.example`) end when it changes. */
  scope?: string | null
}

const NO_SELECTION: readonly string[] = []

/**
 * The composer's image settings (contract S5b): the model, shape,
 * resolution tier and — in a chat — where an image the user asks for goes. Every
 * message carries them as its `image_defaults`; nothing here draws: the server draws
 * only on an explicit ask. The model, shape and tier are remembered as they are picked
 * (a tier the model lacks: its default, the pick kept for one that has it); where is the chat's own.
 * `fill` puts a card's photo or words in the composer (it picks them up by
 * `request.nonce`, with the focus); an edit's photo is marked in the strip, and the
 * message carries it as `edit_photo_id` while it is there. A fill with a `turn`
 * (Regenerate) leaves it with the composer: sent with its words unchanged it is that
 * image turn; the field cleared, the words edited or another fill, and it is gone.
 */
export function useComposerImageSettings({
  source, posts = null, selectedPostIds = NO_SELECTION, enabled = true, scope = null,
}: ComposerImageSettingsOptions) {
  const [modelChoice, setModelChoice] = useState<string | null>(null)
  /** The chat an example's image settings hold (set by its fill, never remembered). */
  const [exampleScope, setExampleScope] = useState<string | null>(null)
  const [aspectChoice, setAspectChoice] = useState<string | null>(null)
  const [resolutionChoice, setResolutionChoice] = useState<string | null>(null)
  const [chosenTarget, setChosenTarget] = useState<ImageTurnTarget | null>(null)
  const [request, setRequest] = useState<{
    nonce: number; photos: ComposerPhoto[]; text: string | null; editing: boolean; turn: ComposerTurn | null
    replaceMediaId: string | null
    /** The fill asks for an image (it has a `source`): the composer shows its price. */
    ask: boolean
    video: AiVideoComposerValue | null
    videoReplace: VideoReplace | null
    videoOn: boolean
    videoChange: { seconds: number | null } | null
    exampleFiles?: File[]
    example: ComposerFill["example"] | null
  } | null>(null)
  const [lastPick, setLastPick] = useState<AiImagePick>({ model: null, aspect: null, resolution: null })
  // Read after mount: localStorage during render is a hydration mismatch (frontend.md).
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a one-time read of the browser's storage
    setLastPick(readLastPick())
  }, [])
  // The account's model changed (an AI app, this chat's words): it is the pick, but under an example's hold.
  useEffect(() => onSavedModels(() => {
    setLastPick(readLastPick())
    if (exampleScope === null) setModelChoice(null)
  }), [exampleScope])
  const models = useAiImageModels(enabled)
  const defaultModel = useImageDefault(models)
  const base = lastPick

  const known = (id: string | null) => (id && (isSubscriptionImageModel(id) || models?.models.some((m) => m.id === id)) ? id : null)
  const pickedModel = modelChoice ?? base.model
  const modelId = known(pickedModel) ?? defaultModel ?? pickedModel
  const model = models?.models.find((m) => m.id === modelId) ?? null
  const aspects = models?.aspects ?? DEFAULT_ASPECTS
  const target = posts ? liveTarget(chosenTarget, posts) : null
  const pickedAspect = aspectChoice ?? base.aspect
  /** The tier picked (kept across models); `resolution` is what the model in force draws for it. */
  const pickedResolution = resolutionChoice ?? base.resolution
  const tier = model ? resolutionFor(model, pickedResolution) : null
  const resolution = tier?.id ?? null
  const resolutions = useMemo(() => model?.resolutions ?? [], [model])

  /** The shape in force: with a photo "Like the photo" by default; without one a "Like the photo" pick falls back. */
  const shapeFor = useCallback((hasPhotos: boolean): string => {
    const plain = (a: string | null) => (a && aspects.includes(a) ? a : null)
    if (pickedAspect === MATCH_ASPECT) return hasPhotos ? MATCH_ASPECT : DEFAULT_ASPECT
    return plain(pickedAspect) ?? (hasPhotos ? MATCH_ASPECT : DEFAULT_ASPECT)
  }, [aspects, pickedAspect])

  /** The settings differ from the defaults: the image pill is lit. */
  const changed = (!!models && !!modelId && modelId !== defaultModel)
    || (!!pickedAspect && pickedAspect !== DEFAULT_ASPECT)
    || (!!model && !!resolution && resolution !== model.default_resolution)
    || !!target

  const setModel = useCallback((id: string) => {
    setModelChoice(id)
    rememberPick(id, null)
    void saveModel("image", id)
  }, [])
  const setAspect = useCallback((aspect: string) => {
    setAspectChoice(aspect)
    rememberPick(null, aspect)
  }, [])
  const setResolution = useCallback((next: string) => {
    setResolutionChoice(next)
    rememberPick(null, null, next)
  }, [])

  /** A message's `image_defaults`: the settings now (a photo in the message: "Like the photo" unless picked);
   * `aspectPicked` says the shape is the user's own pick, square too. */
  const defaults = useCallback((hasPhotos: boolean): ImageDefaults => {
    const aspect = shapeFor(hasPhotos)
    return {
      ...(modelId ? { model: modelId } : {}),
      aspect,
      aspectPicked: !!pickedAspect && aspect === pickedAspect,
      ...(resolution ? { resolution } : {}),
      ...(target ? { target } : {}),
    }
  }, [modelId, shapeFor, pickedAspect, resolution, target])

  const fill = useCallback((next: ComposerFill) => {
    setRequest((prev) => ({
      nonce: (prev?.nonce ?? 0) + 1, photos: next.photos ?? [], text: next.text ?? null, editing: !!next.editing,
      replaceMediaId: next.replaceMediaId ?? null, turn: composerTurnOf(next), ask: !!next.source, video: next.video ?? null,
      videoReplace: next.video ? next.videoReplace ?? null : null, videoOn: !!next.videoOn, videoChange: next.videoChange ?? null, example: next.example ?? null,
      exampleFiles: next.exampleFiles,
    }))
    if (next.example) {
      // The example's own image settings, held in this chat only: picked here they would be remembered.
      const image = next.example.image
      setModelChoice(image?.model ?? null)
      setAspectChoice(image?.aspect ?? null)
      setResolutionChoice(image?.resolution ?? null)
      setExampleScope(scope ?? "")
    }
    if (next.source) captureAiImageOpened(next.source, "composer", !!next.photos?.length)
  }, [scope])

  // Another chat: an example's image settings end, the remembered ones back.
  useEffect(() => {
    if (exampleScope === null || exampleScope === (scope ?? "")) return
    /* eslint-disable react-hooks/set-state-in-effect -- the chat changed under a held example */
    setExampleScope(null)
    setModelChoice(null)
    setAspectChoice(null)
    setResolutionChoice(null)
    setLastPick(readLastPick())
    /* eslint-enable react-hooks/set-state-in-effect */
  }, [scope, exampleScope])

  /** The settings popover opened. */
  const opened = useCallback((hasPhotos: boolean) => {
    if (source) captureAiImageOpened(source, "composer", hasPhotos)
  }, [source])

  return useMemo(() => ({
    scope, enabled, models, defaultModel, model, modelId, aspects, resolutions, resolution, pickedResolution, target, posts, selectedPostIds, request, changed,
    shapeFor, defaults, fill, opened, setModel, setAspect, setResolution,
    setTarget: setChosenTarget,
  }), [scope, enabled, models, defaultModel, model, modelId, aspects, resolutions, resolution, pickedResolution, target, posts, selectedPostIds, request, changed, shapeFor, defaults, fill, opened, setModel, setAspect, setResolution])
}

export type ComposerImageSettings = ReturnType<typeof useComposerImageSettings>
