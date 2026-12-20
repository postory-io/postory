"use client"

import { useCallback, useEffect, useMemo, useState } from "react"

import { forgetComposerVideo, readComposerVideo, rememberComposerVideo, type AiVideoPick } from "@/lib/aiVideoMemory"
import { onSavedModels, saveModel } from "@/lib/savedModels"
import { subscriptionProviderOf } from "@/lib/localAi"
import type { VideoDefaults } from "@/types/session"
import { useAiVideoGeneration } from "@/components/media/useAiVideoGeneration"
import { changerFor } from "@/components/media/VideoChangeSection"
import { retiredVideoModel } from "@/components/media/aiVideoText"
import {
  aiVideoPrice,
  choiceFor,
  type AiVideoChoice,
  type AiVideoComposerValue,
} from "@/components/media/useAiVideoForm"

/** A pick's set fields, as `choiceFor` takes them. */
function wantedOf(pick: AiVideoPick | null): Partial<AiVideoChoice> {
  if (!pick) return {}
  return {
    ...(pick.aspect ? { aspect: pick.aspect } : {}),
    ...(pick.duration ? { duration: pick.duration } : {}),
    ...(pick.resolution ? { resolution: pick.resolution } : {}),
    ...(pick.sound != null ? { sound: pick.sound } : {}),
  }
}

/**
 * The chat composer's video settings (no mode, "the same
 * scheme as images"): the model, length, shape, resolution and sound a video the
 * user asks for in the chat is made with — none until the user picks a model (
 * the pill reads "AI Video"), remembered once picked (`aiVideoMemory`), forgotten
 * by the pill's × (`clear`). Every message carries them as its `video_defaults`. Each setting
 * the model lacks is its nearest, as the Generate window's. A video's photos, clips and audio
 * are the message's attachments; the agent reads their roles from the words ("Photo 5").
 */
export function useComposerVideoSettings(enabled: boolean) {
  const { catalogue } = useAiVideoGeneration(enabled)
  const [saved, setSaved] = useState<AiVideoPick | null>(null)
  /** An example's settings hold this chat (`hold`): never remembered, its messages carry them, none if none. */
  const [held, setHeld] = useState(false)
  /** The model was picked in this composer, for a video they are about to ask for; the one kept as theirs is no such word. */
  const [pickedHere, setPickedHere] = useState(false)
  // Read after mount: localStorage during render is a hydration mismatch (frontend.md).
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a one-time read of the browser's storage
    setSaved(readComposerVideo())
  }, [])
  // The account's model changed (an AI app, this chat's words): it is the pick, but under an example's hold.
  useEffect(() => onSavedModels(() => { if (!held) setSaved(readComposerVideo()) }), [held])

  const models = useMemo(() => catalogue?.models ?? [], [catalogue])
  const model = models.find((m) => m.id === saved?.model) ?? null
  // An upscaler picked there is no video model: it has no settings and makes no new video, so `value`
  // stays null; every message still carries its id.
  const upscaler = catalogue?.upscalers?.find((u) => u.id === saved?.model) ?? null
  // A changer picked there the same way: it changes a video the message sends or names.
  const changer = catalogue?.changers?.find((c) => c.id === saved?.model) ?? null
  // A local subscription's model stays the pick while the list lacks it (its provider off): held, the
  // pill says it is unavailable and messages still carry it (the server refuses it), never a paid model swapped in.
  const heldSubscription = catalogue && saved?.model && !model && subscriptionProviderOf(saved.model) !== null
    ? saved.model : null
  const fallbackModel = heldSubscription ? models.find((m) => m.id === catalogue?.default_model) ?? null : null
  // A held pick keeps its own settings; one it never saved takes the default model's.
  const choice = useMemo(() => (model ? choiceFor(model, wantedOf(saved))
    : fallbackModel ? { ...choiceFor(fallbackModel, {}), ...wantedOf(saved) } : null), [model, fallbackModel, saved])
  const modelId = model?.id ?? heldSubscription

  const value = useMemo<AiVideoComposerValue | null>(
    () => (modelId && choice ? { model: modelId, choice } : null),
    [modelId, choice],
  )

  /** The most a video with these settings costs; a photo in the message counted. */
  const priceFor = useCallback((hasPhotos: boolean): number | null => {
    if (!model || !choice) return null
    return aiVideoPrice(model, choice, hasPhotos, 0)
  }, [model, choice])

  /**
   * The window's Done or close, a chat video's Edit, an image's Make a video: the settings remembered — except under
   * an example's hold, where every change is this chat's only and nothing is remembered (round 2: closing
   * the window in an example's chat saved the example's model as the user's own; was: a save ended the hold).
   */
  const keep = useCallback((pick: AiVideoPick) => {
    if (!held) {
      rememberComposerVideo(pick)
      // A tool (an upscaler, a changer) is this browser's pick alone: it makes no new video.
      if (pick.model && catalogue?.models.some((m) => m.id === pick.model)) void saveModel("video", pick.model)
    }
    setSaved(pick)
  }, [held, catalogue])

  /**
   * A pick of a model or tool taken off the list: set to its replacement, its settings the nearest it
   * takes, and said on the pill (`retiredFrom`, its old name) — a changed setting the next message carries, never a
   * video started on it unasked (a costly model's offer is still checked first).
   */
  const [retiredFrom, setRetiredFrom] = useState<string | null>(null)
  useEffect(() => {
    const gone = catalogue && saved?.model ? retiredVideoModel(saved.model, catalogue) : null
    if (!gone || !saved) return
    const stand = catalogue?.models.find((m) => m.id === gone.replacement)
    const tool = catalogue?.upscalers?.find((u) => u.id === gone.replacement || u.key === gone.replacement)
      ?? catalogue?.changers?.find((c) => c.id === gone.replacement || c.key === gone.replacement)
    if (!stand && !tool) return
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the catalogue's answer moves a stored pick once
    setRetiredFrom(gone.label)
    keep(stand ? { model: stand.id, ...choiceFor(stand, wantedOf(saved)) }
      : { model: tool!.id, aspect: null, duration: null, resolution: null, sound: null })
  }, [catalogue, saved, keep])
  const save = useCallback((next: AiVideoComposerValue) => {
    setRetiredFrom(null)
    setPickedHere(true)
    keep({ model: next.model, ...next.choice })
  }, [keep])

  /** The window's Done with an upscaler or a changer picked. */
  const saveTool = useCallback((id: string) => {
    setRetiredFrom(null)
    keep({ model: id, aspect: null, duration: null, resolution: null, sound: null })
  }, [keep])

  /** A video's Change: the changer that takes a clip of `seconds`, the one held first, picked. */
  const pickChanger = useCallback((seconds: number | null) => {
    const id = changerFor(catalogue?.changers ?? [], saved?.model ?? null, seconds)
    if (id) saveTool(id)
  }, [catalogue, saved, saveTool])

  /** The pill's ×: no model again ("AI Video"); under an example's hold only this chat's, the remembered pick kept. */
  const clear = useCallback(() => {
    setRetiredFrom(null)
    setPickedHere(false)
    if (!held) {
      forgetComposerVideo()
      void saveModel("video", null)
    }
    setSaved(null)
  }, [held])

  /** "Use this example": its settings (none: no video) for this chat only, never remembered. */
  const hold = useCallback((next: AiVideoComposerValue | null, tool?: string) => {
    setRetiredFrom(null)
    setSaved(tool ? { model: tool, aspect: null, duration: null, resolution: null, sound: null }
      : next ? { model: next.model, ...next.choice } : null)
    setHeld(true)
  }, [])

  /** Another chat: the hold ends, the remembered pick back. */
  const release = useCallback(() => {
    setHeld(false)
    setPickedHere(false)
    setSaved(readComposerVideo())
  }, [])

  /** A message's `video_defaults` under a hold (`{}`: none — the remembered pick is not this chat's); else undefined. */
  const heldDefaults = useCallback((): VideoDefaults | undefined => {
    if (!held) return undefined
    return {
      ...(saved?.model ? { model: saved.model } : {}),
      ...(choice?.aspect ? { aspect: choice.aspect } : {}),
      ...(choice?.duration ? { durationS: choice.duration } : {}),
      ...(choice?.resolution ? { resolution: choice.resolution } : {}),
      ...(choice && saved?.model ? { sound: choice.sound } : {}),
    }
  }, [held, saved, choice])

  return useMemo(() => ({ catalogue, model, upscaler, changer, heldSubscription, retiredFrom, choice, value, priceFor, save,
    saveTool, pickChanger, clear, held, pickedHere, hold, release, heldDefaults }),
  [catalogue, model, upscaler, changer, heldSubscription, retiredFrom, choice, value, priceFor, save, saveTool, pickChanger,
    clear, held, pickedHere, hold, release, heldDefaults])
}

export type ComposerVideoSettings = ReturnType<typeof useComposerVideoSettings>
