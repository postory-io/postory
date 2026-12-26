"use client"

import { TrialNote } from "@/components/billing/plans/TrialNote"
import { NextStepLabel } from "@/components/billing/plans/NextStepLabel"
import { VideoPlayer } from "@/components/ui/video-player"
import { useEffect, useRef, useState } from "react"
import { Download, Loader2, Pencil, SlidersHorizontal, VideoOff } from "lucide-react"
import { cn } from "@/lib/utils"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { useBuyCredits } from "@/components/billing/BillingLimitProvider"
import { expectedSecondsOf, usualTime, VideoProgress } from "@/components/chat/cards/VideoMakingFrame"
import { useDialogSkills } from "@/components/skills/useDialogSkills"
import { Button } from "@/components/ui/button"
import { EmptyState } from "@/components/ui/empty-state"
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal"
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext"
import { useLocalAiProviders } from "@/hooks/useLocalAiProviders"
import { reportClientError } from "@/lib/reportClientError"
import { usePlanGate } from "@/components/billing/plans/usePlanGate"
import { isLimitError } from "@/services/api"
import type { SkillKind } from "@/types/skill"
import { quoteAiVideo, type AiVideoFrameRef, type AiVideoGeneration, type AiVideoModels, type AiVideoQuote, type AiVideoTarget, type AiVideoUpscaleOptions, type AiVideoChangeOptions, type GenerateAiVideoInput } from "@/services/aiVideos"

import { aiVideoFailureText, aiVideoPlaceText, aiVideoSubscriptionName, peopleVideoModel, videoLeftOutLines } from "./aiVideoText"
import { AiVideoChargedLine, AiVideoChargeNote, AiVideoPriceTag, AiVideoSettingsPrice, AiVideoTakesCharged } from "@/components/media/aiVideoCharge"
import { useAiVideoGeneration, type AiVideoTake } from "./useAiVideoGeneration"
import type { PostVideoStatus } from "./usePostVideos"
import { variantsCap, VariantsSection } from "./aiVariants"
import { AI_BODY, AI_FOOTER, AI_HEADER, AI_RESULT_ACTIONS, AI_SETTINGS_GRID, AI_TITLE, AI_WINDOW_MOBILE, PROMPT_ACTION } from "./promptBar"
import { VideoPromptBar } from "./VideoPromptBar"
import { VideoSettingsSections } from "./VideoChips"
import { useAttachedUpscaleOptions, VideoUpscaleHowTo, VideoUpscaleSection } from "./VideoUpscaleSection"
import { useAttachedChangeOptions, VideoChangeHowTo, VideoChangeSection } from "./VideoChangeSection"
import { changerPriceText, upscalerPriceText } from "@/components/media/videoToolPrice"
import {
  aiVideoPrice,
  choiceFor,
  referenceRefs,
  referenceSeconds,
  useAiVideoForm,
  type AiVideoChoice,
  type AiVideoComposerValue,
  type AiVideoFormController,
  type AiVideoPickedPhoto,
  type AiVideoPrefill,
  type AiVideoReference,
  type AiVideoReferenceAudio,
  type AiVideoSource,
} from "./useAiVideoForm"

/** Where the dialog's video goes: a post's target is made (or found) at Generate. */
export type AiVideoDialogTarget =
  | {
      kind: "post"
      /** Makes (or returns) the saved post the video lands on. */
      ensurePostId: () => Promise<string>
      /** A thread part other than the first; omitted = part 1. */
      segmentId?: string | null
      /** A part only the composer has: on no part until the save lists it. */
      unplaced?: boolean
      /** The part's current text (maybe unsaved), read at each Generate. */
      postText?: () => string | null
      /** The chat offer card it was opened from (Options…): the card shows what it made. */
      offerId?: string | null
    }
  | { kind: "chat"; sessionId: string; offerId?: string | null }

export interface AiVideoDialogProps {
  mode?: "generate"
  open: boolean
  onOpenChange: (open: boolean) => void
  target: AiVideoDialogTarget
  /** Where it opens from (`ai_video_opened`). */
  source: AiVideoSource
  /** What the form opens with (a chat card's Options…: its model, photo). */
  prefill?: AiVideoPrefill | null
  /** The finished generation, once per take made (also when the dialog was closed meanwhile). */
  onGenerated?: (generation: AiVideoGeneration) => void
  /** A post's places left for a new video: Variants offers no more (none: no cap, the library's). */
  freePlaces?: number
  /** The post's own videos the server knows are not on it (`usePostVideos`): the ones being made are followed here. */
  postVideos?: AiVideoGeneration[]
  /** What its opener says while the window is closed. */
  onStatus?: (status: PostVideoStatus) => void
  /** False: one take, no Variants (a chat card's window: the card shows the one video it made). */
  withVariants?: boolean
  /**
   * A new prefill for a window kept mounted (the Media page's Edit, a selection's Generate): each new
   * value loads `prefill` into the form when the window opens, unless a video is being made.
   */
  prefillKey?: number
  /** Lines said above the prompt bar with this prefill (an input gone, the reference). */
  notes?: string[]
}

/** The skills a video follows: the server applies `general` and `video` ones (VIDEO_KINDS). */
const VIDEO_SKILL_KINDS: SkillKind[] = ["general", "video"]

/** What one Generate sent: a Regenerate and the people model's offer send it again. */
interface VideoRequest {
  model: string
  prompt: string
  choice: AiVideoChoice
  startFrame: AiVideoFrameRef | null
  endFrame: AiVideoFrameRef | null
  startPhoto: AiVideoPickedPhoto | null
  endPhoto: AiVideoPickedPhoto | null
  /** The videos the clip follows (a model with `takes_reference_video`): every one. */
  references: AiVideoReference[]
  /** Photos of what appears in the clip (a model with `takes_reference_photos`). */
  referencePhotos: AiVideoPickedPhoto[]
  /** The audio the clip moves to (a model with `takes_reference_audio`). */
  referenceAudios?: AiVideoReferenceAudio[]
  replaceMediaId: string | null
  /** The skills it follows (their ids). */
  skillIds?: string[]
  /** Takes of it (Variants, 1–4); none: one. */
  variants?: number
  /** The video it continues from its end. */
  continueVideo?: AiVideoReference | null
}

/**
 * The offer after a real-person refusal: the same request on the model that takes real people and everything the clip
 * carries (`peopleVideoModel`), its nearest shape and length. None where no model does: a clip without the logo is
 * not the one asked for.
 */
export function peopleFallback(catalogue: AiVideoModels | null, request: VideoRequest | null): { request: VideoRequest; price: number | null; label: string } | null {
  const people = request && peopleVideoModel(catalogue, {
    photos: request.referencePhotos.length, videos: request.references.length, audios: request.referenceAudios?.length,
  })
  if (!people || !request || people.id === request.model) return null
  const choice = choiceFor(people, request.choice)
  return {
    request: {
      ...request, model: people.id, choice, endFrame: people.frames.includes("last_frame") ? request.endFrame : null,
    },
    price: aiVideoPrice(people, choice, !!request.startFrame, referenceSeconds(request.references)),
    label: people.label,
  }
}

/** When the server took this video's request (a video picked up after a reload counts from it). */
function askedAt(phase: AiVideoTake["phase"]): number | null {
  const at = phase.kind === "working" && phase.generation ? Date.parse(phase.generation.created_at) : NaN
  return Number.isFinite(at) ? at : null
}

/** Generate is off, or "Buy credits" takes its place: the dialog's footer logic, tested on its own. */
export function generateState(input: { price: number | null; balance: number | null; missing: string | null; busy: boolean }):
  { kind: "buy"; needed: number } | { kind: "generate"; disabled: boolean } {
  const { price, balance, missing, busy } = input
  if (!busy && typeof balance === "number" && price !== null && balance < price) {
    return { kind: "buy", needed: Math.ceil(price - balance) }
  }
  return { kind: "generate", disabled: busy || missing !== null }
}

/**
 * The Generate video window, laid out as the chat's Video settings: the models beside their settings; the prompt bar is pinned under it — the frames,
 * the reference, the words and "Generate · up to N credits". The video is
 * made in minutes; the dialog may close meanwhile (its opener keeps it mounted, so
 * the result still lands). Done: the clip plays, with Download and Edit settings &
 * regenerate (on a post the new one takes the old one's place). Nothing is charged
 * for a refused or failed video.
 */
function AiVideoGenerateWindow({ open, onOpenChange, target, source, prefill = null, onGenerated, prefillKey, notes = [], freePlaces, withVariants = true, postVideos, onStatus }: AiVideoDialogProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const { catalogue, catalogueError, retryCatalogue, phase, takes, start, adopt, recheck, reset } = useAiVideoGeneration(open)
  const form = useAiVideoForm(catalogue, prefill)
  const { nameOf } = useLocalAiProviders()
  /** The picked model's subscription by name ("Grok"), null for an API model. */
  const subscription = aiVideoSubscriptionName(form.pickedModel?.id, nameOf)
  const skills = useDialogSkills(open, VIDEO_SKILL_KINDS)
  const gateBalance = useOptionalCalendarGate()?.creditBalance ?? null
  const balance = typeof gateBalance === "number" ? gateBalance : null
  const { openBuyCredits } = useBuyCredits()
  const [preparing, setPreparing] = useState(false)
  /** When this window's Generate was pressed: the making frame's timer counts from it. */
  const [startedAt, setStartedAt] = useState<number | null>(null)
  const [prepareFailed, setPrepareFailed] = useState(false)
  const [lastRequest, setLastRequest] = useState<VideoRequest | null>(null)
  /** The form's own request (`formKey`) when its last Generate or fallback ran. */
  const [ranForm, setRanForm] = useState<string | null>(null)
  /** The model picked in this window when its last Generate ran; null: none ran here (a video picked up as it opened). */
  const [ranOn, setRanOn] = useState<string | null>(null)
  const delivered = useRef(new Set<string>())
  /** Variants: takes of this prompt one Generate makes. A chat card's window makes its one (its offer). */
  const [variants, setVariants] = useState(1)
  const variantsOffered = withVariants && target.kind === "post" && !target.offerId
  /**
   * A chat offer's video was made here: its offer is spent. The server answers a made offer's start with that
   * video, so every later Generate (Edit settings & regenerate) sends none: a new video of its own.
   */
  const offerSpent = useRef(false)
  const doneRef = useRef<HTMLButtonElement>(null)

  // `ai_video_opened` once per opening (the dialog stays mounted while closed).
  const openCounted = useRef(false)
  useEffect(() => {
    if (!open) {
      openCounted.current = false
      return
    }
    if (openCounted.current) return
    openCounted.current = true
    analytics.capture("ai_video_opened", {
      source: prefill?.source ?? source, target: target.kind,
      photo_prefilled: !!prefill?.startPhoto,
      reference_prefilled: !!prefill?.references?.length,
    })
    // Every opening starts at one take (never remembered).
    setVariants(1)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // A new prefill for the kept window (the Media page's Edit or selection): loaded as it opens,
  // never over a video being made (its result still lands; the next opening loads it).
  const loadedKey = useRef(prefillKey)
  const [shownNotes, setShownNotes] = useState<string[]>(notes)
  useEffect(() => {
    if (!open || prefillKey === undefined || loadedKey.current === prefillKey) return
    if (phase.kind === "working" || phase.kind === "unknown") return
    loadedKey.current = prefillKey
    form.load(prefill ?? {})
    // The notes belong to the prefill loaded here, which waits out a video being made.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setShownNotes(notes)
    reset()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, prefillKey])

  // One already being made for this post is followed, never paid for again.
  const idle = phase.kind === "idle" && !preparing
  useEffect(() => {
    if (!idle || !postVideos?.length || !adopt(postVideos)) return
    // eslint-disable-next-line react-hooks/set-state-in-effect -- its clock and words are its own, not the last Generate's
    setStartedAt(null)
    setLastRequest(null)
    setRanOn(null)
  }, [idle, postVideos, adopt])

  const done = phase.kind === "done" ? phase.generation : null
  const doneSubscription = done ? aiVideoSubscriptionName(done.model, nameOf) : null
  // The result's Done takes the focus once the set is settled (the form and the pressed Generate are gone).
  const focusedFor = useRef<string | null>(null)
  useEffect(() => {
    if (!done || focusedFor.current === done.id) return
    focusedFor.current = done.id
    offerSpent.current = true
    requestAnimationFrame(() => doneRef.current?.focus())
  }, [done])
  // Each take made reaches its opener once, in the order they finish.
  useEffect(() => {
    for (const take of takes) {
      if (take.phase.kind !== "done" || delivered.current.has(take.id)) continue
      const made = take.phase.generation
      delivered.current.add(take.id)
      offerSpent.current = true
      // One line per reason: several takes the post could not take say it once.
      if (target.kind === "post" && made.placed === false) toast.info(aiVideoPlaceText(made.place_reason, intl), { id: `ai-video-place-${made.place_reason ?? ""}` })
      onGenerated?.(made)
    }
  }, [takes, onGenerated, target.kind, intl])
  /** Several takes of one start: they show side by side, each as it is. */
  const multi = takes.length > 1

  const working = phase.kind === "working" || preparing
  const unknown = phase.kind === "unknown" ? phase : null
  // A failure belongs to the model picked when Generate was pressed (a fallback runs on it too): another model
  // picked after it, its line and its fallback go.
  const failed = phase.kind === "failed" && (ranOn === null || ranOn === (form.pickedModel?.id ?? null)) ? phase : null
  const outside = working || unknown ? "making" : failed ? "failed" : null
  useEffect(() => { onStatus?.(outside) }, [onStatus, outside])
  const busy = working
  const variantCap = variantsCap(target.kind === "post" ? freePlaces : null, !!form.replaceMediaId)
  const takeCount = variantsOffered ? Math.min(variants, variantCap) : 1
  // The quote and the models price one take; Generate and the balance check, all of them.
  const price = form.price === null ? null : form.price * takeCount
  const footer = generateState({ price, balance, missing: form.missing, busy })
  // A retired model (an old video's, the last Generate's) is made with its replacement: said, with what it can't take;
  // the price is the replacement's and nothing starts until Generate.
  const retiredNotes = form.pickedModel && form.retiredFrom ? [
    formatMessage(
      { id: "ai_video.retired_switched", defaultMessage: "{old} is no longer offered, so this video is set to {model}." },
      { old: form.retiredFrom, model: form.pickedModel.label },
    ),
    ...(form.endLeftOut ? [formatMessage(
      { id: "ai_video.end_photo_left_out", defaultMessage: "{model} takes no end photo, so it is left out." },
      { model: form.pickedModel.label },
    )] : []),
    ...(form.referencesLeftOut ? [formatMessage(
      { id: "ai_video.references_left_out", defaultMessage: "{model} can't follow a reference video, so the reference videos are left out." },
      { model: form.pickedModel.label },
    )] : []),
    ...(form.referencePhotosOver > 0 ? [formatMessage(
      { id: "ai_video.reference_photos_over", defaultMessage: "{model} takes at most {max} reference photos, so {count, plural, one {# is} other {# are}} left out." },
      { model: form.pickedModel.label, max: form.maxReferencePhotos, count: form.referencePhotosOver },
    )] : []),
  ] : []
  // A model that can't put a photo into the clip leaves the reference photos out, said (they come back on a switch back).
  const leftOutNotes = form.pickedModel ? [
    ...(form.referencePhotosLeftOut ? [formatMessage(
      { id: "ai_video.reference_photos_left_out", defaultMessage: "{model} can't put photos into a video, so the reference photos are left out — edit the prompt if it mentions them." },
      { model: form.pickedModel.label },
    )] : []),
    // The audio stays picked and comes back on a switch to a model that takes it; this model gets none.
    ...(form.referenceAudioLeftOut ? [formatMessage(
      { id: "ai_video.reference_audio_left_out", defaultMessage: "{model} can't follow audio, so the audio is left out." },
      { model: form.pickedModel.label },
    )] : []),
  ] : []
  // The set a Generate sends with the elements the words and skills name: quoted as the user types,
  // shown here ("3 of 9 reference photos", what is left out and why), and sent as it is.
  const quoteInput = (request: VideoRequest): Omit<GenerateAiVideoInput, "idempotencyKey"> => ({
    model: request.model, prompt: request.prompt, aspect: request.choice.aspect, durationS: request.choice.duration,
    resolution: request.choice.resolution, sound: request.choice.sound, startFrame: request.startFrame,
    endFrame: request.endFrame, target: { kind: "library" },
    referenceVideos: request.references.length ? referenceRefs(request.references) : null,
    referencePhotos: request.referencePhotos.map((p) => p.ref),
    referenceAudios: request.referenceAudios?.length ? request.referenceAudios.map((a) => ({ kind: "library" as const, id: a.id })) : null,
    skillIds: request.skillIds,
    continueVideo: request.continueVideo ? { kind: request.continueVideo.kind ?? "library", id: request.continueVideo.id } : null,
  })
  const formRequest = (): VideoRequest | null => (form.pickedModel && form.choice ? {
    model: form.pickedModel.id, prompt: form.trimmed, choice: form.choice,
    startFrame: form.startRef, endFrame: form.endRef,
    startPhoto: form.startRef ? { ref: form.startRef, url: form.start.url } : null,
    endPhoto: form.endRef ? { ref: form.endRef, url: form.end.url } : null,
    references: form.references,
    referencePhotos: form.usedReferencePhotos,
    referenceAudios: form.referenceAudios,
    replaceMediaId: form.replaceMediaId,
    skillIds: skills.chosenIds,
    variants: takeCount,
    continueVideo: form.continueVideo,
  } : null)
  /** What the form asks for, its previews left out (an upload that settles changes its address, not the request). */
  const formKey = () => {
    const request = formRequest()
    return request && JSON.stringify({ ...quoteInput(request), variants: request.variants })
  }
  // Offered only while the form still asks for what was refused: it sends that request, never a form changed since.
  const fallback = failed?.code === "real_person_refused" && formKey() === ranForm ? peopleFallback(catalogue, lastRequest) : null
  // As many takes on the people model as were asked for, priced together.
  const fallbackPrice = fallback?.price != null ? fallback.price * (fallback.request.variants ?? 1) : null
  const wantsQuote = (request: VideoRequest | null) => !!request && (/[@/]/.test(request.prompt) || (request.skillIds?.length ?? 0) > 0)
  const shownRequest = open && !working && !done ? formRequest() : null
  const quoteKey = wantsQuote(shownRequest) ? JSON.stringify(quoteInput(shownRequest as VideoRequest)) : null
  const [quote, setQuote] = useState<{ key: string; value: AiVideoQuote } | null>(null)
  useEffect(() => {
    if (!quoteKey) return
    const aborted = new AbortController()
    const timer = setTimeout(() => {
      quoteAiVideo(JSON.parse(quoteKey), aborted.signal)
        .then((value) => setQuote({ key: quoteKey, value }))
        .catch(() => undefined)  // a refusal shows at Generate, worded there
    }, 500)
    return () => { clearTimeout(timer); aborted.abort() }
  }, [quoteKey])
  const shownQuote = quote && quote.key === quoteKey ? quote.value : null
  const quoteNotes = shownQuote ? [
    ...(shownQuote.element_map.some((e) => e.photos.length > 0) && shownQuote.max_reference_photos > 0 ? [formatMessage(
      { id: "ai_video.reference_count", defaultMessage: "{count} of {max} reference photos" },
      { count: shownQuote.reference_photos.length, max: shownQuote.max_reference_photos },
    )] : []),
    ...videoLeftOutLines(shownQuote.left_out, { modelId: shownQuote.model, side: form.endRef && !form.startRef ? "end" : "start", catalogue, intl }),
  ] : []
  // A continuation: how this model carries the clip on; a model that can do neither, said.
  const continueModel = { model: form.pickedModel?.label ?? "" }
  const continueNotes = form.continueVideo && form.pickedModel ? [
    form.continuesBy === "reference"
      ? formatMessage({ id: "ai_video.continue.reference", defaultMessage: "Continues the video from its end: {model} extends it (reference video 1). Write only what happens next." }, continueModel)
      : form.continuesBy === "frame"
        ? formatMessage({ id: "ai_video.continue.frame", defaultMessage: "Continues the video from its end: {model} starts on its last frame. Write only what happens next." }, continueModel)
        : formatMessage({ id: "ai_video.continue.none", defaultMessage: "{model} can't continue a video. Pick one that can: {models}." },
          { ...continueModel, models: intl.formatList((catalogue?.models ?? []).filter((m) => m.continues_by).map((m) => m.label), { type: "disjunction" }) }),
  ] : []
  // Made for this post in the last day and kept in the library: said where the user looks for it.
  const left = (postVideos ?? []).filter((g) => g.status === "succeeded" && g.placed === false).length
  const leftNotes = left ? [formatMessage(
    { id: "ai_video.post_left_in_library", defaultMessage: "{count, plural, one {A video made for this post is in your media library: the post couldn't take it.} other {# videos made for this post are in your media library: the post couldn't take them.}}" },
    { count: left },
  )] : []
  const extraNotes = [...leftNotes, ...retiredNotes, ...continueNotes, ...leftOutNotes, ...quoteNotes]
  const notesNow = extraNotes.length ? [...shownNotes, ...extraNotes] : shownNotes

  const run = async (request: VideoRequest) => {
    setStartedAt(() => Date.now())
    setPreparing(true)
    setPrepareFailed(false)
    const offerId = offerSpent.current ? null : target.offerId ?? null
    let resolved: AiVideoTarget
    if (target.kind === "post") {
      try {
        resolved = {
          kind: "post", postId: await target.ensurePostId(), segmentId: target.segmentId, unplaced: target.unplaced,
          postText: target.postText?.() ?? null, offerId,
        }
      } catch (err) {
        if (!isLimitError(err)) {
          reportClientError("prepare post for AI video", err)
          setPrepareFailed(true)
        }
        setPreparing(false)
        return
      }
    } else {
      resolved = target.kind === "chat" ? { ...target, offerId } : target
    }
    setLastRequest(request)
    setRanForm(formKey())
    setRanOn(form.pickedModel?.id ?? null)
    form.remember(request.model, request.choice)
    // The elements' files resolved now and sent as they are: nothing joins between what was shown and the charge.
    let frozen: AiVideoQuote | null = null
    if (wantsQuote(request)) {
      const key = JSON.stringify(quoteInput(request))
      frozen = quote?.key === key ? quote.value : await quoteAiVideo(quoteInput(request)).catch(() => null)
    }
    const own = {
      ...quoteInput(request), source: prefill?.source ?? source, target: resolved,
      replaceMediaId: request.replaceMediaId, variants: request.variants ?? 1,
    }
    try {
      // `own` names the ask: a quote that failed at one press and worked at the next is still the same start.
      await start(frozen ? {
        ...own,
        referenceVideos: frozen.reference_videos.map((r) => ({ kind: r.kind, id: r.id })),
        referencePhotos: frozen.reference_photos.map((p) => ({ kind: p.kind, id: p.id })),
        // A voice's sample too; a quote from before voices keeps the request's own audio.
        ...(frozen.reference_audios ? { referenceAudios: frozen.reference_audios.map((a) => ({ kind: a.kind, id: a.id })) } : {}),
        elementReferences: false,
      } : own, own)
    } finally {
      setPreparing(false)
    }
  }

  const generate = () => {
    const request = formRequest()
    if (footer.kind !== "generate" || footer.disabled || !request) return
    void run(request)
    skills.markUsed(skills.chosenIds)
  }

  /** Back to the form with what made this video; on a post the next one takes its place. */
  const editAndRegenerate = (generation: AiVideoGeneration) => {
    offerSpent.current = true  // a regeneration is a new video, never the offer's (its card keeps the first)
    const request = lastRequest
    form.load({
      prompt: request?.prompt ?? generation.prompt,
      model: request?.model ?? generation.model,
      aspect: generation.aspect, duration: generation.duration_s, resolution: generation.resolution, sound: generation.sound,
      ...(request ? {
        startPhoto: request.startPhoto, endPhoto: request.endPhoto, references: request.references,
        referencePhotos: request.referencePhotos, referenceAudios: request.referenceAudios ?? [],
      } : {
        // Picked up as the window opened: what it was made from, as the server names it.
        startPhoto: generation.start_frame ? { ref: generation.start_frame, url: null } : null,
        endPhoto: generation.end_frame ? { ref: generation.end_frame, url: null } : null,
        references: (generation.reference_videos ?? []).map((r) => ({ id: r.id, kind: r.kind, url: null, seconds: r.seconds ?? null })),
        referencePhotos: (generation.reference_photos ?? []).map((ref) => ({ ref, url: null })),
        referenceAudios: [],
      }),
      // Several takes: the next ones go beside them (which one to replace is the user's, by the post's own remove).
      replaceMediaId: !multi && target.kind === "post" && generation.placed && generation.media ? generation.media.id : null,
    })
    setShownNotes([])
    reset()
    requestAnimationFrame(() => document.getElementById("ai-video-prompt")?.focus())
  }

  const close = (next: boolean) => {
    if (!next && !working && !unknown) {
      if (done) {
        form.load({})
        setShownNotes([])
      }
      reset()
      setPrepareFailed(false)
    }
    onOpenChange(next)
  }

  const subtitle = done && multi
    ? done.target === "post"
      ? formatMessage({ id: "ai_video.subtitle_done_variants_post", defaultMessage: "They're on your post now (any it couldn't take went to your media library). Remove the ones you don't keep." })
      : done.target === "chat"
        ? formatMessage({ id: "ai_video.subtitle_done_variants_chat", defaultMessage: "They're in this chat now." })
        : formatMessage({ id: "ai_video.subtitle_done_variants_library", defaultMessage: "They're in your media library. Keep the best and delete the rest there." })
    : done
    ? done.target === "post" && done.placed
      ? done.replace_media_id
        ? formatMessage({ id: "ai_video.subtitle_done_replace", defaultMessage: "It took the old video's place on your post." })
        : formatMessage({ id: "ai_video.subtitle_done_post", defaultMessage: "It's on your post now." })
      : done.target === "chat"
        ? formatMessage({ id: "ai_video.subtitle_done_chat", defaultMessage: "It's in this chat now." })
        : formatMessage({ id: "ai_video.subtitle_done_library", defaultMessage: "It's in your media library." })
    : form.replaceMediaId
      ? formatMessage({ id: "ai_video.subtitle_replace", defaultMessage: "The new video takes this one's place on your post." })
      : target.kind === "post"
        ? formatMessage({ id: "ai_video.subtitle_post", defaultMessage: "Pick the model and its settings, then your words. It goes on this post when it's ready." })
        : formatMessage({ id: "ai_video.subtitle_chat", defaultMessage: "Pick the model and its settings, then your words. It appears in this chat when it's ready." })

  const making = phase.kind === "working" ? phase.generation?.model ?? null : null
  const makingLabel = catalogue?.models.find((m) => m.id === (making ?? lastRequest?.model))?.label ?? (lastRequest || preparing ? form.pickedModel?.label : null) ?? null

  const videoUrl = done?.video?.url ?? done?.media?.public_url ?? null

  // The takes are made side by side: the slowest one's usual time, once the server says it.
  const expected = Math.max(0, ...takes.map((take) => expectedSecondsOf(take.phase.kind === "working" ? take.phase.generation : null) ?? 0))
  const usual = expected ? usualTime(expected, intl) : "none"

  const status = working ? (
    <p className="text-dim" data-testid="ai-video-progress">
      {multi
        ? formatMessage({
          id: "ai_video.working_takes",
          defaultMessage: "Making {count} videos. {time, select, none {You} other {Usually about {time}; you}} can close this window.",
        }, { count: takes.length, time: usual })
        : formatMessage({
          id: "ai_video.working_one",
          defaultMessage: "Making your video. {time, select, none {You} other {Usually about {time}; you}} can close this window.",
        }, { time: usual })}
    </p>
  ) : unknown ? (
    <p className="text-wait-text" data-testid="ai-video-unknown">
      {formatMessage({ id: "ai_video.still_working", defaultMessage: "Still working — check again in a minute." })}
    </p>
  ) : prepareFailed ? (
    <p className="text-destructive" data-testid="ai-video-failed">
      {formatMessage({ id: "ai_video.failed_prepare", defaultMessage: "Couldn't save your post for the video. Try again." })}
    </p>
  ) : failed ? (
    <p className="text-destructive" data-testid="ai-video-failed" data-code={failed.code}>
      {aiVideoFailureText(failed.code, intl, {
        retryAt: failed.retryAt, limit: failed.limit, issue: failed.issue, replacement: failed.replacement, model: failed.generation?.model ?? lastRequest?.model ?? null, catalogue,
        subscription: aiVideoSubscriptionName(failed.generation?.model ?? lastRequest?.model, nameOf),
      })}
    </p>
  ) : footer.kind === "buy" ? (
    <p className="text-dim" data-testid="ai-video-short">
      {formatMessage({ id: "ai_video.short", defaultMessage: "Not enough credits for this video." })}
    </p>
  ) : form.missing === "continue_with_frame" ? (
    <p className="text-wait-text" data-testid="ai-video-continue-with-frame">
      {formatMessage({ id: "ai_video.continue_with_frame", defaultMessage: "This part starts on the video's last frame, so it takes no start photo or references. Remove them." })}
    </p>
  ) : form.missing === "frame_with_references" ? (
    <p className="text-wait-text" data-testid="ai-video-frame-with-references">
      {formatMessage({ id: "ai_video.frame_with_references", defaultMessage: "A video can't start or end on a photo and also use references. Remove the photo or the references." })}
    </p>
  ) : <AiVideoChargeNote subscription={subscription} price={price} />

  const action = unknown ? (
    <Button variant="accent" data-testid="ai-video-recheck" onClick={() => recheck(unknown.id)} className={PROMPT_ACTION}>
      {formatMessage({ id: "ai_video.check_again", defaultMessage: "Check again" })}
    </Button>
  ) : fallback && !busy && fallbackPrice !== null && typeof balance === "number" && balance < fallbackPrice ? (
    <Button variant="accent" className={PROMPT_ACTION} data-testid="ai-video-buy-credits" onClick={() => openBuyCredits({ neededCredits: Math.ceil(fallbackPrice - balance) })}>
      <NextStepLabel />
    </Button>
  ) : fallback && !busy ? (
    // One click makes it on the people model with the same photo and words; the form stays for another try.
    <Button
      variant="accent"
      className={PROMPT_ACTION}
      data-testid="ai-video-fallback"
      disabled={fallbackPrice === null}
      onClick={() => void run(fallback.request)}
    >
      <span className="whitespace-normal">
        {formatMessage(
          { id: "ai_video.fallback_people", defaultMessage: "Make it with {model}" },
          { model: fallback.label, credits: fallbackPrice ?? 0 },
        )}
      </span>
    </Button>
  ) : footer.kind === "buy" ? (
    <Button variant="accent" className={PROMPT_ACTION} data-testid="ai-video-buy-credits" onClick={() => openBuyCredits({ neededCredits: footer.needed })}>
      <NextStepLabel />
    </Button>
  ) : (
    <Button variant="accent" className={PROMPT_ACTION} data-testid="ai-video-generate" onClick={generate} disabled={footer.disabled}>
      {busy ? (
        <span className="flex items-center gap-2">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          {formatMessage({ id: "ai_video.generating", defaultMessage: "Generating…" })}
        </span>
      ) : (
        <>
          <span className="text-base font-medium">{formatMessage({ id: "ai_video.generate", defaultMessage: "Generate" })}</span>
          <AiVideoPriceTag price={price} />
        </>
      )}
    </Button>
  )

  return (
    <ResponsiveModal open={open} onOpenChange={close} variant="dialog">
      <ResponsiveModalContent
        data-testid="ai-video-dialog"
        className="h-[92dvh] max-h-[92dvh] sm:max-w-6xl md:h-[min(900px,94vh)] md:max-h-[94vh]"
        classNameWrapperMobile={AI_WINDOW_MOBILE}
      >
        <ResponsiveModalHeader className={AI_HEADER}>
          <ResponsiveModalTitle className={AI_TITLE}>
            {formatMessage({ id: "ai_video.title", defaultMessage: "Generate a video" })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription data-testid="ai-video-subtitle">{subtitle}</ResponsiveModalDescription>
        </ResponsiveModalHeader>

        <div className={AI_BODY} data-vaul-no-drag>
          {catalogueError && !catalogue ? (
            <EmptyState
              icon={VideoOff}
              title={formatMessage({ id: "ai_video.models_failed", defaultMessage: "Couldn't load the video models" })}
              action={
                <Button variant="outline" onClick={retryCatalogue}>
                  {formatMessage({ id: "ai_video.retry", defaultMessage: "Try again" })}
                </Button>
              }
            />
          ) : multi && (working || done) ? (
            <div className="flex flex-col items-center gap-4" data-testid="ai-video-result">
              <VideoTakesGrid
                takes={takes}
                startedAt={startedAt}
                model={makingLabel}
                destination={target.kind}
                failureText={(take) => aiVideoFailureText(take.code, intl, {
                  retryAt: take.retryAt, issue: take.issue, model: take.generation?.model ?? lastRequest?.model ?? null, catalogue,
                  subscription: aiVideoSubscriptionName(take.generation?.model ?? lastRequest?.model, nameOf),
                })}
              />
              {done && <AiVideoTakesCharged takes={takes} />}
            </div>
          ) : done ? (
            <div className="flex h-full min-h-0 flex-col items-center justify-center gap-4" data-testid="ai-video-result">
              {videoUrl && (
                <VideoPlayer
                  wrapperClassName="w-fit"
                  src={videoUrl}
                  controls
                  autoPlay
                  muted
                  loop
                  playsInline
                  className="max-h-[62dvh] w-auto max-w-full rounded-2xl border border-line2 bg-black shadow-card"
                  data-testid="ai-video-player"
                />
              )}
              <AiVideoChargedLine done={done} subscription={doneSubscription} />
            </div>
          ) : working ? (
            // Being made: the clip's own frame coming to life, its step and time (the chat card's).
            <div className="flex h-full min-h-0 flex-col items-center justify-center" data-testid="ai-video-making">
              <VideoProgress
                status={phase.kind === "working" ? phase.generation?.status ?? "queued" : "queued"}
                startedAt={startedAt ?? askedAt(phase)}
                testId="ai-video-making-progress"
                photoUrl={lastRequest?.startPhoto?.url ?? (preparing && form.startRef ? form.start.url : null)}
                heading={false}
                model={makingLabel}
                destination={target.kind}
                expectedSeconds={expectedSecondsOf(phase.kind === "working" ? phase.generation : null)}
              />
            </div>
          ) : !catalogue ? (
            <div className="flex h-40 items-center justify-center" aria-hidden><Loader2 className="size-5 animate-spin text-dim" /></div>
          ) : (
            <VideoSettingsBody
              catalogue={catalogue} form={form} disabled={busy} clearable
              variants={variantsOffered ? { value: takeCount, onChange: setVariants, cap: variantCap, onPost: target.kind === "post" && freePlaces != null } : undefined}
            />
          )}
        </div>

        <div className={AI_FOOTER}>
          {done ? (
            <div className={AI_RESULT_ACTIONS}>
              {/* Several takes: each its own Download, on its tile. */}
              {!multi && videoUrl && (
                <Button variant="outline" asChild className="h-11 px-5">
                  {/* A cross-origin file ignores `download`: it opens in a new tab, where it saves. */}
                  <a href={videoUrl} target="_blank" rel="noopener noreferrer" download data-testid="ai-video-download">
                    <Download className="size-4" aria-hidden />
                    {formatMessage({ id: "ai_video.download", defaultMessage: "Download" })}
                  </a>
                </Button>
              )}
              <Button variant="outline" data-testid="ai-video-edit" onClick={() => editAndRegenerate(done)} className="h-11 px-5">
                <Pencil className="size-4" aria-hidden />
                {formatMessage({ id: "ai_video.edit_regenerate", defaultMessage: "Edit settings & regenerate" })}
              </Button>
              <Button ref={doneRef} variant="accent" onClick={() => close(false)} className="h-11 px-6">
                {formatMessage({ id: "ai_video.done", defaultMessage: "Done" })}
              </Button>
            </div>
          ) : (
            <div className="flex flex-col gap-2">
              {notesNow.length > 0 && (
                <ul className="flex flex-col gap-0.5 px-1 text-[13px] text-dim" data-testid="ai-video-notes">
                  {notesNow.map((note) => <li key={note}>{note}</li>)}
                </ul>
              )}
              <TrialNote kind="video" price={price} className="px-1 text-[13px]" />
              <div aria-live="polite" className="min-h-5 px-1 text-[13px]">{status}</div>
              <VideoPromptBar form={form} catalogue={catalogue} disabled={busy} skills={skills} action={action} />
            </div>
          )}
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}

/**
 * Both windows' body, one layout everywhere ("…"):
 * the models (summaries, badges,
 * prices at the chosen settings) beside the length, resolution, shape and sound.
 */
/** The chat's tools beside the video models: the changer or upscaler picked (its model id) and the attached video's
 * prices for each. */
interface VideoTools {
  value: string | null
  pick: (id: string | null) => void
  upscaleClip: AiVideoUpscaleOptions | null
  changeClip: AiVideoChangeOptions | null
}

/** A settings panel: a soft fill and a hairline, so the models and their settings read as two blocks. */
const SETTINGS_PANEL = "rounded-2xl border border-line2 bg-glass-chip/40 p-4"

function VideoSettingsBody({ catalogue, form, disabled = false, clearable = false, compact = false, hasPhotos, tools, variants }: {
  catalogue: AiVideoModels
  form: AiVideoFormController
  disabled?: boolean
  clearable?: boolean
  /** Only the picked model's row says what it makes (the Create video window, where the list ran past the fold). */
  compact?: boolean
  /** The chat message has a photo, priced as its start (the settings windows); unset: the form's own start photo. */
  hasPhotos?: boolean
  /** The Generate window alone: how many takes one Generate makes (Variants). */
  variants?: { value: number; onChange: (n: number) => void; cap: number; onPost: boolean }
  /** The chat's settings alone: the changers and upscalers under the models — a video
   * model, a changer or an upscaler picked, one at a time; each priced for the message's attached video. */
  tools?: VideoTools
}) {
  const { formatMessage } = useIntl()
  const upscalers = tools ? catalogue.upscalers ?? [] : []
  const changers = tools ? catalogue.changers ?? [] : []
  const upscaler = upscalers.find((u) => u.id === tools?.value) ?? null
  const changer = changers.find((c) => c.id === tools?.value) ?? null
  const added = form.referencesAdd(hasPhotos)
  const pickModel = (id: string) => { tools?.pick(null); form.setModel(id) }
  const { openUpgrade } = usePlanGate()
  const pickTool = (id: string) => {
    if (openUpgrade("video_editing")) return
    form.clearModel()
    tools?.pick(id)
  }
  const clearTitle = formatMessage({ id: "ai_video.model_clear", defaultMessage: "Click to pick no model" })
  // The list is long: in the chat's window the picked one's side stays in view while it scrolls.
  const side = cn(SETTINGS_PANEL, tools && "md:sticky md:top-0 md:self-start")
  return (
    <div className="flex flex-col gap-6">
      {/* The models and the chosen model's settings, each on its own panel (the two read as one bare list). */}
      <fieldset disabled={disabled} className={cn(AI_SETTINGS_GRID, "gap-x-4 md:max-lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]")} data-testid="ai-video-settings-top">
        <div className={cn(SETTINGS_PANEL, "grid grid-cols-2 content-start gap-x-4 gap-y-3 md:max-lg:[&_.tabular-nums]:min-w-0")}>
          <VideoSettingsSections part="models" models={catalogue.models} model={form.pickedModel} heldId={form.heldSubscription} choice={form.choice} onModel={pickModel} onClearModel={clearable ? form.clearModel : undefined} onChoice={form.set} compact={compact} priceOn={(m, at) => form.priceOn(m, at, hasPhotos)} />
          {added > 0 && (
            <p className="col-span-2 text-xs text-dim" data-testid="ai-video-references-add">
              {formatMessage(
                { id: "ai_video.references_add", defaultMessage: "{count, plural, one {The reference video adds} other {The reference videos add}} {credits, plural, one {# credit} other {# credits}}." },
                { count: form.references.length, credits: added },
              )}
            </p>
          )}
          {tools && changers.length > 0 && (
            <VideoChangeSection
              changers={changers}
              clip={tools.changeClip}
              value={changer?.id ?? null}
              onChange={pickTool}
              onClear={clearable ? () => tools.pick(null) : undefined}
              clearTitle={clearTitle}
            />
          )}
          {tools && upscalers.length > 0 && (
            <VideoUpscaleSection
              upscalers={upscalers}
              clip={tools.upscaleClip}
              value={upscaler?.id ?? null}
              onChange={pickTool}
              onClear={clearable ? () => tools.pick(null) : undefined}
              clearTitle={clearTitle}
            />
          )}
        </div>
        {changer ? (
          <VideoChangeHowTo changer={changer} clip={tools?.changeClip ?? null} className={cn(side, "flex min-h-52 flex-col gap-3")} />
        ) : upscaler ? (
          <VideoUpscaleHowTo upscaler={upscaler} clip={tools?.upscaleClip ?? null} className={cn(side, "flex min-h-52 flex-col items-center justify-center gap-2 text-center")} />
        ) : form.pickedModel ? (
          <div className={cn(side, "grid grid-cols-2 content-start gap-x-4 gap-y-3 max-sm:[&>*]:col-span-2 md:max-lg:[&>*]:col-span-2")}>
            <VideoSettingsSections part="options" models={catalogue.models} model={form.pickedModel} choice={form.choice} onModel={form.setModel} onChoice={form.set} />
            {variants && <VariantsSection {...variants} />}
          </div>
        ) : (
          <div className={cn(SETTINGS_PANEL, "flex min-h-40 flex-col items-center justify-center gap-2 text-center")} data-testid="ai-video-settings-empty">
            <SlidersHorizontal className="size-5 text-faint" aria-hidden />
            <p className="max-w-60 text-sm text-dim">
              {formatMessage({ id: "ai_video.settings_pick_model", defaultMessage: "Pick a model to set its length, resolution and shape" })}
            </p>
          </div>
        )}
      </fieldset>
    </div>
  )
}

/**
 * Several takes of one prompt (Variants), two a row, each as it is: being made (its own step and time),
 * the clip with its own Download, or what went wrong (the others go on).
 */
function VideoTakesGrid({ takes, startedAt, model, destination, failureText }: {
  takes: AiVideoTake[]
  startedAt: number | null
  model: string | null
  destination: AiVideoTarget["kind"]
  failureText: (failed: Extract<AiVideoTake["phase"], { kind: "failed" }>) => string
}) {
  const { formatMessage } = useIntl()
  return (
    <ul className="grid w-full grid-cols-1 gap-3 sm:grid-cols-2" data-testid="ai-video-variants">
      {takes.map(({ id, phase }) => {
        const made = phase.kind === "done" ? phase.generation : null
        const url = made ? made.video?.url ?? made.media?.public_url ?? null : null
        return (
          <li
            key={id}
            className="flex min-h-40 min-w-0 flex-col items-center justify-center gap-2 rounded-2xl border border-line2 bg-glass-chip/40 p-3"
            data-testid="ai-video-variant"
            data-state={phase.kind}
          >
            {made ? (
              <>
                {url && (
                  <VideoPlayer
                    wrapperClassName="w-fit max-w-full"
                    src={url}
                    controls
                    muted
                    loop
                    playsInline
                    className="max-h-[36dvh] w-auto max-w-full rounded-xl bg-black"
                  />
                )}
                {url && (
                  <Button variant="outline" size="sm" asChild>
                    {/* A cross-origin file ignores `download`: it opens in a new tab, where it saves. */}
                    <a href={url} target="_blank" rel="noopener noreferrer" download data-testid="ai-video-variant-download">
                      <Download className="size-3.5" aria-hidden />
                      {formatMessage({ id: "ai_video.download", defaultMessage: "Download" })}
                    </a>
                  </Button>
                )}
              </>
            ) : phase.kind === "failed" ? (
              <p className="px-2 text-center text-sm text-destructive" data-testid="ai-video-variant-failed">{failureText(phase)}</p>
            ) : phase.kind === "unknown" ? (
              <p className="px-2 text-center text-sm text-wait-text">
                {formatMessage({ id: "ai_video.still_working", defaultMessage: "Still working — check again in a minute." })}
              </p>
            ) : (
              <VideoProgress
                status={phase.kind === "working" ? phase.generation?.status ?? "queued" : "queued"}
                startedAt={startedAt ?? askedAt(phase)}
                testId="ai-video-variant-progress"
                heading={false}
                model={model}
                destination={destination}
                expectedSeconds={expectedSecondsOf(phase.kind === "working" ? phase.generation : null)}
              />
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** Settings mode (the chat composer's Video pill): what its window takes and hands back. */
export interface AiVideoSettingsDialogProps {
  mode: "settings"
  open: boolean
  onOpenChange: (open: boolean) => void
  /** The pill's settings now; null: no model picked yet (the window opens with none, Done off until one is). */
  value: AiVideoComposerValue | null
  /** Done, or closing the window: the settings it ends with. */
  onChange: (value: AiVideoComposerValue) => void
  /** The chat message has a photo: the price counts it. */
  hasPhotos: boolean
  /** The line under the title where the window is not the composer's (a chat card's Settings). */
  description?: string
  /** The chosen model can be clicked off (the composer's pill): closing with none picked calls it. */
  onClear?: () => void
  /** The composer's pill alone: the changers and upscalers are listed too; `value` the one held, `onChange` on one
   * picked, `videoId` the message's attached video (`photos` its photos), which they are then priced for. */
  tools?: { value: string | null; onChange: (id: string) => void; videoId?: string | null; photos?: number }
}

/**
 * The Video pill's window ("too tangled"): what a video asked for in the chat is
 * made with, and nothing else — the model (marks, badges, prices) and its settings laid out at
 * the top, then a footer with Done. The words, photos and
 * reference stay in the chat composer, where the user asks for the video.
 */
function AiVideoSettingsWindow({ open, onOpenChange, value, onChange, hasPhotos, description, onClear, tools }: AiVideoSettingsDialogProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const { catalogue, catalogueError, retryCatalogue } = useAiVideoGeneration(open)
  const form = useAiVideoForm(catalogue, null, { pickOnly: true })
  const { load } = form
  const { nameOf } = useLocalAiProviders()
  const subscription = aiVideoSubscriptionName(form.pickedModel?.id, nameOf)
  const [toolId, setToolId] = useState<string | null>(null)
  const upscaler = catalogue?.upscalers.find((u) => u.id === toolId) ?? null
  const changer = catalogue?.changers.find((c) => c.id === toolId) ?? null
  const upscaleClip = useAttachedUpscaleOptions(open ? tools?.videoId ?? null : null)
  const changeClip = useAttachedChangeOptions(open ? tools?.videoId ?? null : null, tools?.photos ?? 0)

  // Each opening starts from the pill's settings (none picked: no model).
  useEffect(() => {
    if (!open) return
    // eslint-disable-next-line react-hooks/set-state-in-effect -- each opening starts from the pill's pick
    setToolId(tools?.value ?? null)
    load(value
      ? { model: value.model, ...value.choice, references: value.references ?? [], referenceAudios: value.audios ?? [] }
      : { model: null })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const price = form.pickedModel && form.choice ? form.priceOn(form.pickedModel, form.choice, hasPhotos) : null
  /** Something was held when it opened: closing with none picked clears it. */
  const held = !!(value || tools?.value)
  const finish = (next: boolean) => {
    if (!next && (upscaler || changer)) {
      tools?.onChange((upscaler ?? changer)!.id)
    } else if (!next && form.pickedModel && form.choice) {
      onChange({ model: form.pickedModel.id, choice: form.choice, references: form.keptReferences, audios: form.keptReferenceAudios })
    } else if (!next && !form.pickedModel && held && onClear) {
      onClear()
    }
    onOpenChange(next)
  }

  return (
    <ResponsiveModal open={open} onOpenChange={finish} variant="dialog">
      <ResponsiveModalContent
        data-testid="ai-video-dialog"
        data-mode="settings"
        className="h-[92dvh] max-h-[92dvh] sm:max-w-6xl md:h-[min(900px,94vh)] md:max-h-[94vh]"
        classNameWrapperMobile={AI_WINDOW_MOBILE}
      >
        <ResponsiveModalHeader className={AI_HEADER}>
          <ResponsiveModalTitle className={AI_TITLE}>
            {formatMessage({ id: "ai_video.settings_title", defaultMessage: "Video settings" })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription data-testid="ai-video-subtitle">
            {description ?? formatMessage({
              id: "ai_video.subtitle_settings",
              defaultMessage: "Pick the model and its settings here. Then ask in the chat: “make a video of photo 1 where…”.",
            })}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>

        <div className={AI_BODY} data-vaul-no-drag>
          {catalogueError && !catalogue ? (
            <EmptyState
              icon={VideoOff}
              title={formatMessage({ id: "ai_video.models_failed", defaultMessage: "Couldn't load the video models" })}
              action={
                <Button variant="outline" onClick={retryCatalogue}>
                  {formatMessage({ id: "ai_video.retry", defaultMessage: "Try again" })}
                </Button>
              }
            />
          ) : !catalogue ? (
            <div className="flex h-40 items-center justify-center" aria-hidden><Loader2 className="size-5 animate-spin text-dim" /></div>
          ) : (
            <VideoSettingsBody catalogue={catalogue} form={form} hasPhotos={hasPhotos} clearable={!!onClear} tools={tools && { value: toolId, pick: setToolId, upscaleClip, changeClip }} />
          )}
        </div>

        {/* A plain footer, as the Skills gallery's. */}
        <div className="flex shrink-0 items-center justify-end gap-x-4 border-t border-line2 px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] md:px-7 md:py-4">
          <TrialNote kind="video" price={changer || upscaler ? null : price} className="mr-auto" />
          {changer ? (
            <span className="text-sm text-dim" data-testid="ai-video-settings-price">{changerPriceText(changer, changeClip, intl)}</span>
          ) : upscaler ? (
            <span className="text-sm text-dim" data-testid="ai-video-settings-price">{upscalerPriceText(upscaler, upscaleClip, intl)}</span>
          ) : <AiVideoSettingsPrice subscription={subscription} price={price} />}
          <Button variant="accent" className="min-w-28" data-testid="ai-video-settings-done" onClick={() => finish(false)} disabled={!form.pickedModel && !upscaler && !changer && !(onClear && held)}>
            {formatMessage({ id: "ai_video.done", defaultMessage: "Done" })}
          </Button>
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}

/**
 * The Video pill window's body laid out in place, not in a window (the Create video window's top,
 * "…"): each pick is the composer's setting at once (`onChange`),
 * so the pill under it and the chat it starts read the same; clicking the model off clears it (`onClear`).
 */
export function AiVideoSettingsPanel({ value, onChange, onClear, hasPhotos = false, tools }: {
  value: AiVideoComposerValue | null
  onChange: (value: AiVideoComposerValue) => void
  onClear: () => void
  /** The message has a photo: the prices count it. */
  hasPhotos?: boolean
  /** The changer or upscaler the composer holds (its model id) and the pick of one: listed under the models, priced
   * for the message's attached video (`videoId`). */
  tools?: { value: string | null; onChange: (id: string) => void; videoId?: string | null }
}) {
  const { formatMessage } = useIntl()
  const { catalogue, catalogueError, retryCatalogue } = useAiVideoGeneration(true)
  const form = useAiVideoForm(catalogue, null, { pickOnly: true })
  const upscaleClip = useAttachedUpscaleOptions(tools?.videoId ?? null)
  const changeClip = useAttachedChangeOptions(tools?.videoId ?? null, hasPhotos ? 1 : 0)
  const { load } = form
  // A changer or upscaler picked here is the composer's at once (a Change opens with one); the models' sync below
  // then leaves it alone.
  const toolId = tools?.value ?? null
  const toolHeld = useRef(toolId)
  useEffect(() => { toolHeld.current = toolId }, [toolId])
  const { clearModel } = form
  // One picked from outside (a Change): the video model the panel showed is no longer the pick.
  useEffect(() => { if (toolId) clearModel() }, [toolId, clearModel])
  const pickTool = (id: string | null) => {
    toolHeld.current = id
    if (id) tools?.onChange(id)
    else onClear()
  }
  // Starts from the composer's settings once the models are known; later picks flow out, never back in.
  const loaded = useRef(false)
  useEffect(() => {
    if (!catalogue || loaded.current) return
    loaded.current = true
    // A tool picked as the window opened (a Change): the settings the composer held before it are not the pick.
    load(value && !toolHeld.current ? { model: value.model, ...value.choice } : { model: null })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [catalogue])
  const sent = useRef<string | null>(null)
  const { pickedModel, choice } = form
  // A pick set after the panel loaded (a retired model's replacement; the panel showed none
  // while the pill named it): taken in while nothing is picked here, the next sync its baseline, not a change.
  useEffect(() => {
    if (!loaded.current || !value || pickedModel || toolHeld.current) return
    sent.current = null
    load({ model: value.model, ...value.choice })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value])
  useEffect(() => {
    if (!loaded.current || !catalogue) return
    const next = pickedModel && choice ? JSON.stringify({ model: pickedModel.id, choice }) : ""
    if (sent.current === null) { sent.current = next; return }
    if (next === sent.current) return
    sent.current = next
    // The panel's own models give way to a tool picked outside; only a pick made here replaces it (`pickModel`).
    if (toolHeld.current) return
    if (pickedModel && choice) onChange({ model: pickedModel.id, choice })
    else onClear()
  }, [pickedModel, choice, catalogue, onChange, onClear])

  if (catalogueError && !catalogue) {
    return (
      <EmptyState
        icon={VideoOff}
        title={formatMessage({ id: "ai_video.models_failed", defaultMessage: "Couldn't load the video models" })}
        action={<Button variant="outline" onClick={retryCatalogue}>{formatMessage({ id: "ai_video.retry", defaultMessage: "Try again" })}</Button>}
      />
    )
  }
  if (!catalogue) return <div className="flex h-40 items-center justify-center" aria-hidden><Loader2 className="size-5 animate-spin text-dim" /></div>
  return (
    <VideoSettingsBody catalogue={catalogue} form={form} clearable compact hasPhotos={hasPhotos}
      tools={tools && { value: toolId, pick: pickTool, upscaleClip, changeClip }} />
  )
}

/**
 * The Generate video window, one component for every place as the Skills
 * gallery is: generate mode (the default: the Media library, a post, a chat card) makes
 * the video here; settings mode is the chat composer's Video pill.
 */
export function AiVideoDialog(props: AiVideoDialogProps | AiVideoSettingsDialogProps) {
  return props.mode === "settings" ? <AiVideoSettingsWindow {...props} /> : <AiVideoGenerateWindow {...props} />
}
