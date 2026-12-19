"use client"

import { TrialNote } from "@/components/billing/plans/TrialNote"
import { useCallback, useEffect, useRef, useState } from "react"
import { ImageOff, Loader2, Pencil, RefreshCw } from "lucide-react"
import { useIntl } from "react-intl"

import { NextStepLabel } from "@/components/billing/plans/NextStepLabel"
import { useElementImages } from "@/components/elements/useElementImages"
import { elementTokens } from "@/components/elements/elementTokens"
import { useBuyCredits } from "@/components/billing/BillingLimitProvider"
import { GeneratedImageInfo } from "@/components/chat/attachments/GeneratedImageInfo"
import { useChatPosts } from "@/components/chat/attachments/ChatPostsContext"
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
import { useSubscriptionNameOf } from "@/hooks/useLocalAiProviders"
import { reportClientError } from "@/lib/reportClientError"
import { cn } from "@/lib/utils"
import { MATCH_ASPECT, type AiImageGeneration, type AiImageReference } from "@/services/aiImages"
import { isLimitError } from "@/services/api"
import { chatPhotoFromLibrary } from "@/services/chatAttachments"

import { useDialogSkills } from "@/components/skills/useDialogSkills"
import type { Skill, SkillKind } from "@/types/skill"

import { AiImagePromptBar } from "./AiImagePromptBar"
import { AiImageSettings } from "./AiImageSettings"
import { captureAiImageOpened, type AiImageSource } from "./aiImageAnalytics"
import { AI_BODY, AI_FOOTER, AI_HEADER, AI_RESULT_ACTIONS, AI_SETTINGS_GRID, AI_TITLE, AI_WINDOW_MOBILE, PROMPT_ACTION } from "./promptBar"
import { aiImageFailureText } from "./aiImageText"
import { AiImageChargedLine, AiImageChargeNote, AiImagePriceTag, aiImageRegenerateLabel, AiImageTakesCharged } from "@/components/media/aiImageCharge"
import { useAiImageGeneration, type AiImageTake } from "./useAiImageGeneration"
import { variantsCap, VariantsSection } from "./aiVariants"
import { aiImagePrice, distinctElementImages, useAiImageForm, type AiImagePickedPhoto, type AiImagePrefill } from "./useAiImageForm"

/** On a post (the post composer; in a chat, a thread's part): the image is made here and lands on the post. */
export interface AiImageDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** What the dialog opens with (an Edit). */
  prefill?: AiImagePrefill | null
  /** Where it opens from when its prefill names none. */
  source?: AiImageSource
  /** Makes (or returns) the saved post the image lands on. */
  ensurePostId?: () => Promise<string>
  /** A thread part other than the first; omitted = part 1. */
  segmentId?: string | null
  /** For a part only the composer has: the image is on no part until the save lists it. */
  unplaced?: boolean
  /** The part's current text (maybe unsaved), read at each Generate: the prompt is written from it and the words. */
  postText?: () => string | null
  /** The stored image, once it is on the post (also when the dialog was closed meanwhile): once per take made. */
  onGenerated: (generation: AiImageGeneration) => void
  /** The post's places left for new files: Variants offers no more (none: no cap, the library's). */
  freePlaces?: number
}

interface DirectRequest {
  prompt: string
  model: string
  aspect: string
  references: AiImageReference[]
  replaceMediaId: string | null
  source: AiImageSource
  /** Each post image among `references` with a library copy: post media id → asset id. */
  assets: Record<string, string>
  ownPhotos?: { ref?: AiImageReference; assetId?: string | null; url?: string | null }[]
  /** The skills it follows (their ids). */
  skillIds?: string[]
  /** Takes of it (Variants, 1–4); none: one. */
  variants?: number
}

/** The post images among the picked photos that have a library copy. */
function libraryCopies(photos: AiImagePickedPhoto[]): Record<string, string> {
  return Object.fromEntries(photos.flatMap((photo) =>
    photo.ref.kind === "post_media" && photo.assetId ? [[photo.ref.id, photo.assetId]] : []))
}

/**
 * The request a Regenerate sends after `generation`: in place of the image just
 * made, from the same photos. A photo it took the place of is off the post (the
 * server refuses it): its library copy, made a chat photo, is the base instead;
 * without one, the image just made is.
 */
export async function regenerateRequest(request: DirectRequest, generation: AiImageGeneration): Promise<DirectRequest> {
  const made = generation.media
  const replaced = generation.replace_media_id ?? request.replaceMediaId
  const assets = { ...request.assets, ...(made?.asset_id ? { [made.id]: made.asset_id } : {}) }
  let references = request.references
  let ownPhotos = request.ownPhotos
  if (replaced && references.some((ref) => ref.kind === "post_media" && ref.id === replaced)) {
    let base: AiImageReference | null = null
    const assetId = request.assets[replaced]
    if (assetId) {
      try {
        base = { kind: "chat_photo", id: (await chatPhotoFromLibrary(assetId)).id }
      } catch (err) {
        reportClientError("copy the replaced image for Regenerate", err)
      }
    }
    if (!base && made) {
      base = { kind: "post_media", id: made.id }
      // A fallback to the new image is a different file: count its kit overlap anew.
      ownPhotos = ownPhotos?.map((photo) => photo.ref?.kind === "post_media" && photo.ref.id === replaced
        ? { ref: base!, assetId: made.asset_id, url: made.public_url }
        : photo)
    }
    const swapped = references.flatMap((ref) => (ref.kind === "post_media" && ref.id === replaced ? (base ? [base] : []) : [ref]))
    references = swapped.filter((ref, i) => swapped.findIndex((r) => r.kind === ref.kind && r.id === ref.id) === i)
  }
  return {
    ...request, references, assets, ownPhotos, replaceMediaId: made?.id ?? request.replaceMediaId, source: "result_regenerate",
  }
}

/**
 * The AI image dialog on a post: the image is
 * made here and lands on the post, with Edit and Regenerate on the result. A chat's
 * own image requests have no dialog: its composer's image mode is the one place for
 * the words and photos; only a thread's part keeps this one there. Nothing is
 * paid until Generate; a failed generation charges nothing. Laid out as the Generate video
 * window: the models beside the shape, the prompt bar pinned under them —
 * the photos, the words, the elements and "Generate · up to N credits".
 */
export function AiImageDialog(props: AiImageDialogProps) {
  const { open, onOpenChange } = props
  const direct = props
  const intl = useIntl()
  const subscriptionNameOf = useSubscriptionNameOf()
  const { formatMessage } = intl
  const { models, modelsError, loadModels, phase, takes, start, recheck, reset } = useAiImageGeneration(open)
  const prefill = props.prefill ?? null
  const form = useAiImageForm(models, prefill, open)
  // A skill that draws in its own shape (Create character: 16:9) sets it; the user may pick another after.
  const { setAspect } = form
  const takeSkillShape = useCallback((skill: Skill) => { if (skill.aspect) setAspect(skill.aspect) }, [setAspect])
  const skills = useDialogSkills(open, IMAGE_SKILL_KINDS, takeSkillShape)
  // A thread part's dialog in a chat: "From this chat" offers the chat's photos.
  const chatPhotos = useChatPosts()?.photos.filter((photo) => !photo.video)
  const balance = useOptionalCalendarGate()?.creditBalance ?? null
  const { openBuyCredits } = useBuyCredits()
  const [preparing, setPreparing] = useState(false)
  /** The post the image lands on could not be saved: nothing was started. */
  const [prepareFailed, setPrepareFailed] = useState(false)
  const delivered = useRef(new Set<string>())
  const doneButtonRef = useRef<HTMLButtonElement>(null)
  const [lastRequest, setLastRequest] = useState<DirectRequest | null>(null)
  // `ai_image_opened` once per opening (a direct dialog stays mounted while closed).
  const openedSource: AiImageSource = prefill?.source ?? props.source ?? "post_card"
  // Where the next Generate is asked from: the entry point, then the result's Edit (the form keeps it).
  const [source, setSource] = useState<AiImageSource>(openedSource)
  const prefilledPhotos = (prefill?.photos?.length ?? 0) > 0
  /** Variants: takes of this prompt one Generate makes, held to the post's free places. */
  const [variants, setVariants] = useState(1)
  // Counted for this opening: StrictMode's second effect run (dev) is no second one.
  const openCounted = useRef(false)
  useEffect(() => {
    if (!open) {
      openCounted.current = false
      return
    }
    if (openCounted.current) return
    openCounted.current = true
    captureAiImageOpened(openedSource, "direct", prefilledPhotos)
    // Every opening starts at one take (never remembered).
    setVariants(1)
    // Only an opening counts: a prefill changing while open is not a new one.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])
  const freePlaces = props.freePlaces
  const variantCap = variantsCap(freePlaces, !!form.replaceMediaId)
  const takeCount = Math.min(variants, variantCap)

  const onGenerated = direct.onGenerated
  const doneGeneration = phase.kind === "done" ? phase.generation : null
  // Each take made reaches the post's media once, in the order they finish.
  useEffect(() => {
    for (const take of takes) {
      if (take.phase.kind !== "done" || delivered.current.has(take.id)) continue
      delivered.current.add(take.id)
      onGenerated(take.phase.generation)
    }
  }, [takes, onGenerated])
  /** Several takes of one start: they show side by side, each as it is. */
  const multi = takes.length > 1

  const max = models?.prompt_max ?? 2000
  const trimmed = form.prompt.trim()
  const working = phase.kind === "working" || preparing
  const unknown = phase.kind === "unknown" ? phase : null
  const tracking = working || !!unknown
  const busy = working
  const price = form.price === null ? null : form.price * takeCount
  const tooManyPhotos = form.photoCount > form.maxPhotos
  const short = typeof balance === "number" && price !== null && price > 0 && balance < price

  const runDirect = async (request: DirectRequest) => {
    setPreparing(true)
    setPrepareFailed(false)
    let postId: string
    try {
      if (!direct.ensurePostId) throw new Error("AI image dialog has no post")
      postId = await direct.ensurePostId()
    } catch (err) {
      // A credit limit is the global dialog's; any other failure is said here.
      if (!isLimitError(err)) {
        reportClientError("prepare post for AI image", err)
        setPrepareFailed(true)
      }
      setPreparing(false)
      return
    }
    setLastRequest(request)
    form.remember(request.model, request.aspect)
    try {
      await start({
        postId, segmentId: direct.segmentId, unplaced: direct.unplaced, postText: direct.postText?.() ?? null, ...request,
      })
    } catch {
      // The hook shows the failure; a limit is the global dialog's.
    } finally {
      setPreparing(false)
    }
  }

  const generate = () => {
    if (!form.pickedModel || !trimmed || form.uploading || form.elementBlocked || tooManyPhotos) return
    void runDirect({
      prompt: trimmed, model: form.pickedModel.id, aspect: form.shape, references: form.references,
      replaceMediaId: form.replaceMediaId, source, assets: libraryCopies(form.picked), ownPhotos: form.ownPhotos, skillIds: skills.chosenIds,
      variants: takeCount,
    })
    skills.markUsed(skills.chosenIds)
  }

  /** Edit the image just made: it is the photo, "What to change?" is empty, the new one takes its place. */
  const editResult = async (generation: AiImageGeneration) => {
    if (!generation.media) return
    form.load({
      photos: [{
        ref: { kind: "post_media", id: generation.media.id }, url: generation.media.public_url,
        assetId: generation.media.asset_id ?? null,
      }],
      editing: true,
      model: generation.model,
      replaceMediaId: generation.media.id,
    })
    setSource("result_edit")
    reset()
  }

  /**
   * The same request again: one take, a new image in place of the one just made; several, as many
   * new ones beside them (the post's room allowing) — the user keeps the best and removes the rest.
   */
  const regenerateResult = async (generation: AiImageGeneration) => {
    const request = lastRequest
    if (!request || preparing || regenerateBlocked) return
    setPreparing(true)
    const next = await regenerateRequest(request, generation)
    await runDirect(multi ? { ...next, replaceMediaId: null, variants: regenerateTakes } : next)
  }

  const close = (next: boolean) => {
    if (!next && !tracking) {
      reset()
      setPrepareFailed(false)
    }
    onOpenChange(next)
  }

  // Once done the form is gone: the subtitle says where the image is now.
  const subtitle = multi && doneGeneration
    ? doneGeneration.replace_media_id
      ? formatMessage({ id: "ai_image.subtitle_done_variants_replace", defaultMessage: "The first took the old image's place; the others were added beside it. Remove the ones you don't keep." })
      : formatMessage({ id: "ai_image.subtitle_done_variants", defaultMessage: "They're on your post now. Remove the ones you don't keep." })
    : doneGeneration
    ? doneGeneration.replace_media_id
      ? formatMessage({ id: "ai_image.subtitle_done_replace", defaultMessage: "It took the old image's place on your post." })
      : formatMessage({ id: "ai_image.subtitle_done", defaultMessage: "It's on your post now." })
    : form.replaceMediaId
      ? formatMessage({ id: "ai_image.subtitle_replace", defaultMessage: "Describe the change. The new image takes this one's place on your post." })
      : formatMessage({ id: "ai_image.subtitle", defaultMessage: "Describe the picture or ask for one that fits your post. It's added when it's ready." })
  const regenerateModel = lastRequest ? models?.models.find((m) => m.id === lastRequest.model) : null
  const replayElement = useElementImages(lastRequest?.prompt, form.elements)
  const replayCount = lastRequest
    ? (lastRequest.ownPhotos?.length ?? lastRequest.references.length) + distinctElementImages(lastRequest.ownPhotos ?? [], replayElement.images).length
    : 0
  const replayUnready = replayElement.checking || replayElement.unknown || (!!lastRequest && elementTokens(lastRequest.prompt).length > 0 && !form.elements.loaded)
  const replayTooMany = !!regenerateModel && replayCount > regenerateModel.max_references
  const regenerateBlocked = replayUnready || replayTooMany
  // Several takes come again as many, beside them: no more than the post has room for.
  const regenerateTakes = multi ? Math.min(lastRequest?.variants ?? 1, variantsCap(freePlaces, false)) : 1
  const regenerateRoomless = multi && freePlaces != null && freePlaces <= 0
  const regeneratePrice = lastRequest && regenerateModel && !replayUnready
    ? aiImagePrice(regenerateModel, replayCount > 0) * regenerateTakes
    : null
  const elementNotice = (blocked: boolean, over: boolean, count: number, limit: number) => blocked || over ? (
    <div role="status" className="flex items-center gap-2 text-sm text-dim" data-testid="ai-image-element-status">
      <span>{over
        ? formatMessage({ id: "ai_image.element_photo_limit", defaultMessage: "{count} photos selected. This model allows {max}. Remove a photo or element." }, { count, max: limit })
        : form.elements.isLoading && !(doneGeneration ? replayElement.unknown : form.elementImages.unknown)
          ? formatMessage({ id: "ai_image.element_loading", defaultMessage: "Loading elements…" })
          : formatMessage({ id: "elements.load_failed", defaultMessage: "Couldn’t load your elements" })}</span>
      {blocked && (!form.elements.isLoading || (doneGeneration ? replayElement.unknown : form.elementImages.unknown)) && (
        <Button type="button" size="sm" variant="outline" onClick={() => {
          // Retry vanishes on success: leave focus on a control that stays.
          if (doneGeneration) doneButtonRef.current?.focus()
          else document.getElementById("ai-image-prompt")?.focus()
          void form.elements.refresh()
        }}>
          {formatMessage({ id: "elements.retry", defaultMessage: "Retry" })}
        </Button>
      )}
    </div>
  ) : null

  const shapes = form.photoCount > 0 ? [MATCH_ASPECT, ...(models?.aspects ?? DEFAULT_ASPECTS)] : (models?.aspects ?? DEFAULT_ASPECTS)
  const imageUrl = doneGeneration ? doneGeneration.media?.public_url ?? doneGeneration.asset_url ?? null : null

  const status = working ? (
    <p className="flex items-center gap-2 text-dim" data-testid="ai-image-progress">
      <Loader2 className="size-4 shrink-0 animate-spin" aria-hidden />
      {multi
        ? formatMessage({
          id: "ai_image.working_variants",
          defaultMessage: "Drawing {count} images. It takes from 10 seconds to about 2 minutes; you can close this window and they will still be added to your post.",
        }, { count: takes.length })
        : formatMessage({
          id: "ai_image.working",
          defaultMessage: "Drawing your image. It takes from 10 seconds to about 2 minutes; you can close this window and it will still be added to your post.",
        })}
    </p>
  ) : unknown ? (
    <p className="text-wait-text" data-testid="ai-image-unknown">
      {formatMessage({
          id: "ai_image.outcome_unknown",
          defaultMessage: "We couldn't confirm whether the image was made. Check again before generating another.",
        })}
    </p>
  ) : prepareFailed ? (
    <p className="text-destructive" data-testid="ai-image-failed">
      {formatMessage({ id: "ai_image.failed_prepare", defaultMessage: "Couldn't save your post for the image. Try again." })}
    </p>
  ) : phase.kind === "failed" ? (
    <p className="text-destructive" data-testid="ai-image-failed">{aiImageFailureText(phase.code, intl, phase.retryAt, form.modelId, subscriptionNameOf(form.modelId))}</p>
  ) : short ? (
    <p className="text-dim" data-testid="ai-image-short">
      {formatMessage({ id: "studio.card.image_short", defaultMessage: "Not enough credits for this image." })}
    </p>
  ) : <AiImageChargeNote price={price} modelId={form.modelId} />

  const action = unknown ? (
    <Button variant="accent" className={PROMPT_ACTION} data-testid="ai-image-recheck" onClick={() => recheck(unknown.id)}>
      {formatMessage({ id: "ai_image.check_again", defaultMessage: "Check again" })}
    </Button>
  ) : short && !busy ? (
    <Button
      variant="accent"
      className={PROMPT_ACTION}
      data-testid="ai-image-buy-credits"
      onClick={() => openBuyCredits({ neededCredits: Math.ceil((price ?? 0) - (balance as number)) })}
    >
      <NextStepLabel />
    </Button>
  ) : (
    <Button
      variant="accent"
      className={PROMPT_ACTION}
      data-testid="ai-image-generate"
      onClick={generate}
      disabled={!trimmed || !form.pickedModel || busy || form.uploading || form.elementBlocked || tooManyPhotos}
    >
      {busy ? (
        <span className="flex items-center gap-2">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          {formatMessage({ id: "ai_image.generating", defaultMessage: "Generating…" })}
        </span>
      ) : (
        <>
          <span className="text-base font-medium">{formatMessage({ id: "ai_image.generate", defaultMessage: "Generate" })}</span>
          <AiImagePriceTag price={price} />
        </>
      )}
    </Button>
  )

  return (
    <ResponsiveModal open={open} onOpenChange={close} variant="dialog">
      <ResponsiveModalContent
        data-testid="ai-image-dialog"
        className="max-h-[92dvh] sm:max-w-5xl md:max-h-[94vh]"
        classNameWrapperMobile={AI_WINDOW_MOBILE}
      >
        <ResponsiveModalHeader className={AI_HEADER}>
          <ResponsiveModalTitle className={AI_TITLE}>
            {/* An edit's result is still an edit (it took that image's place). */}
            {form.editing
              ? formatMessage({ id: "ai_image.title_edit", defaultMessage: "Edit the image" })
              : formatMessage({ id: "ai_image.title", defaultMessage: "Generate an image" })}
          </ResponsiveModalTitle>
          <ResponsiveModalDescription data-testid="ai-image-subtitle">{subtitle}</ResponsiveModalDescription>
        </ResponsiveModalHeader>

        <div className={AI_BODY} data-vaul-no-drag>
          {modelsError && !models ? (
            <EmptyState
              size="compact"
              icon={ImageOff}
              title={formatMessage({ id: "ai_image.models_failed", defaultMessage: "Couldn't load the image models" })}
              action={
                <Button variant="outline" onClick={loadModels}>
                  {formatMessage({ id: "ai_image.retry", defaultMessage: "Try again" })}
                </Button>
              }
            />
          ) : multi && (working || doneGeneration) ? (
            <div className="flex flex-col items-center gap-4" data-testid="ai-image-result">
              <ImageTakesGrid
                takes={takes}
                failureText={(code, retryAt) => aiImageFailureText(code, intl, retryAt, form.modelId, subscriptionNameOf(form.modelId))}
                // Only once every take is settled: an Edit starts again, and a take still being made would land unseen.
                onEdit={doneGeneration && !busy ? (generation) => void editResult(generation) : null}
              />
              {doneGeneration && elementNotice(replayUnready, replayTooMany, replayCount, regenerateModel?.max_references ?? form.maxPhotos)}
              {doneGeneration && <AiImageTakesCharged takes={takes} />}
            </div>
          ) : doneGeneration ? (
            <div className="flex flex-col items-center gap-4" data-testid="ai-image-result">
              {imageUrl && (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={imageUrl}
                  alt={doneGeneration.media?.alt_text ?? ""}
                  className="max-h-[56dvh] w-auto max-w-full rounded-2xl border border-line2 object-contain shadow-card"
                />
              )}
              {elementNotice(replayUnready, replayTooMany, replayCount, regenerateModel?.max_references ?? form.maxPhotos)}
              <AiImageChargedLine generation={doneGeneration} />
              {doneGeneration.sent_prompt && (
                // The prompt the writer made from the words and the post, as the chat's image shows it.
                // Inset: the Copy button's ring and its -mr-2 stay inside this scrolling box.
                <div className="w-full max-w-2xl px-2 pb-0.5">
                  <GeneratedImageInfo details={{
                    prompt: doneGeneration.sent_prompt, verbatim: false, modelLabel: null, aspect: null, resolution: null, references: [],
                  }} />
                </div>
              )}
            </div>
          ) : (
            // The models (what each is for, what this image costs with each) beside the shape.
            <fieldset disabled={busy} className={cn(AI_SETTINGS_GRID, "md:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]")} data-testid="ai-image-settings-top">
              <div className="grid grid-cols-2 content-start gap-x-4 gap-y-3">
                <AiImageSettings
                  part="models" models={models?.models ?? null} modelId={form.modelId} onModel={form.setModel}
                  withPhotos={form.photoCount > 0 || form.elementBlocked} shapes={shapes} shape={form.shape} onShape={form.setAspect}
                />
              </div>
              <div className="grid grid-cols-2 content-start gap-x-4 gap-y-3">
                <AiImageSettings
                  part="options" models={models?.models ?? null} modelId={form.modelId} onModel={form.setModel}
                  shapes={shapes} shape={form.shape} onShape={form.setAspect}
                />
                <VariantsSection value={takeCount} onChange={setVariants} cap={variantCap} onPost={freePlaces != null} />
              </div>
            </fieldset>
          )}
        </div>

        <div className={AI_FOOTER}>
          {doneGeneration ? (
            <div className={AI_RESULT_ACTIONS}>
              {/* Several takes: each its own Edit, on its tile. */}
              {!multi && doneGeneration.media && (
                <Button variant="outline" className="h-11 px-5" data-testid="ai-image-edit" onClick={() => void editResult(doneGeneration)}>
                  <Pencil className="size-4" aria-hidden />
                  {formatMessage({ id: "ai_image.edit", defaultMessage: "Edit" })}
                </Button>
              )}
              {lastRequest && regenerateModel && (
                <Button
                  variant="outline"
                  className="h-11 px-5"
                  data-testid="ai-image-regenerate"
                  disabled={preparing || regenerateBlocked || regenerateRoomless || (typeof balance === "number" && regeneratePrice !== null && regeneratePrice > 0 && balance < regeneratePrice)}
                  onClick={() => void regenerateResult(doneGeneration)}
                >
                  <RefreshCw className="size-4" aria-hidden />
                  {aiImageRegenerateLabel(regeneratePrice, intl)}
                </Button>
              )}
              <Button ref={doneButtonRef} variant="accent" className="h-11 px-6" onClick={() => close(false)}>
                {formatMessage({ id: "ai_image.done", defaultMessage: "Done" })}
              </Button>
            </div>
          ) : (
            <div className="flex flex-col gap-2">
              {elementNotice(form.elementBlocked, tooManyPhotos, form.photoCount, form.maxPhotos)}
              <TrialNote kind="image" price={price} className="px-1 text-[13px]" />
              <div aria-live="polite" className="min-h-5 px-1 text-[13px]">{status}</div>
              <AiImagePromptBar form={form} promptMax={max} disabled={busy} chatPhotos={chatPhotos} skills={skills} action={action} />
            </div>
          )}
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  )
}

/**
 * Several takes of one prompt (Variants), two a row, each as it is: being drawn, the image with its
 * own Edit, or what went wrong (the others go on).
 */
function ImageTakesGrid({ takes, failureText, onEdit }: {
  takes: AiImageTake[]
  failureText: (code: string, retryAt?: number | null) => string
  /** Edit one made image (none while another start is on its way). */
  onEdit: ((generation: AiImageGeneration) => void) | null
}) {
  const { formatMessage } = useIntl()
  return (
    <ul className="grid w-full max-w-2xl grid-cols-2 gap-3" data-testid="ai-image-variants">
      {takes.map(({ id, phase }, i) => {
        const made = phase.kind === "done" ? phase.generation : null
        const url = made ? made.media?.public_url ?? made.asset_url ?? null : null
        const editable = !!made && !!made.media
        return (
          <li
            key={id}
            className="relative flex aspect-square items-center justify-center overflow-hidden rounded-2xl border border-line2 bg-glass-chip/40"
            data-testid="ai-image-variant"
            data-state={phase.kind}
            aria-label={formatMessage({ id: "ai_variants.take", defaultMessage: "Take {n}" }, { n: i + 1 })}
          >
            {made ? (
              <>
                {url && (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={url} alt={made.media?.alt_text ?? ""} className="size-full object-contain" />
                )}
                {editable && onEdit && (
                  <Button
                    variant="outline"
                    size="sm"
                    className="absolute bottom-2 right-2 bg-background/90"
                    data-testid="ai-image-variant-edit"
                    onClick={() => onEdit(made)}
                  >
                    <Pencil className="size-3.5" aria-hidden />
                    {formatMessage({ id: "ai_image.edit", defaultMessage: "Edit" })}
                  </Button>
                )}
              </>
            ) : phase.kind === "failed" ? (
              <p className="px-4 text-center text-sm text-destructive" data-testid="ai-image-variant-failed">{failureText(phase.code, phase.retryAt)}</p>
            ) : phase.kind === "unknown" ? (
              <p className="px-4 text-center text-sm text-wait-text">
                {formatMessage({ id: "ai_variants.unknown", defaultMessage: "Not confirmed yet" })}
              </p>
            ) : (
              <Loader2 className="size-5 animate-spin text-dim" aria-label={formatMessage({ id: "ai_variants.working", defaultMessage: "Being made" })} />
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** The shapes before the models load: the server's. */
const DEFAULT_ASPECTS = ["1:1", "4:5", "9:16", "16:9"]

/** The skills an image follows: the server applies `general` and `image` ones. */
const IMAGE_SKILL_KINDS: SkillKind[] = ["general", "image"]
