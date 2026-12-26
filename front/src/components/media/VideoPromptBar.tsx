"use client"

import { useEffect, useRef, useState, type ReactNode } from "react"
import { Loader2, X } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { AudioTileFace, AudioTilePlay } from "@/components/media/audio"
import { useComposerElements } from "@/components/elements/useComposerElements"
import { MediaLibraryDialog } from "@/components/media/MediaLibraryDialog"
import { Hint } from "@/components/ui/tooltip"
import type { DialogSkills } from "@/components/skills/useDialogSkills"
import { fileChangedText } from "@/lib/apiErrorText"
import { ALLOWED_IMAGE_TYPES, ALLOWED_VIDEO_TYPES, MODEL_AUDIO_TYPES } from "@/lib/mediaTypes"
import { cn } from "@/lib/utils"
import type { AiVideoModels } from "@/services/aiVideos"
import type { MediaAsset } from "@/services/mediaLibrary"

import { AttachMenu, Captioned, PROMPT_BAR, PromptTools, PromptWords, THUMB, THUMB_REMOVE } from "./promptBar"
import { ReferenceFace } from "./ReferenceFace"
import { assetAudio, audioSeconds, referenceAudioRefusal } from "./aiVideoText"
import { assetReference, referencePickRefusal } from "./mediaAiEdit"
import { takesEndFrame, type AiVideoFormController, type AiVideoFrameSlot, type AiVideoPickedPhoto } from "./useAiVideoForm"

/** An attached photo, the square of the "+" it took the place of, an × to remove it. */
function FrameThumb({ slot, caption, aspect, disabled, testId }: { slot: AiVideoFrameSlot; caption: string; aspect: string; disabled?: boolean; testId: string }) {
  const intl = useIntl()
  return (
    <Captioned caption={caption}>
      <span
        className={cn(THUMB, slot.error && "ring-1 ring-inset ring-block/60")}
        data-testid={`${testId}-crop`}
        data-aspect={aspect}
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- a local blob or a stored photo */}
        {slot.url && <img src={slot.url} alt={caption} className={cn("size-full object-cover", slot.uploading && "opacity-60")} />}
        {slot.uploading && (
          <span role="progressbar" aria-label={intl.formatMessage({ id: "ai_video.photo_uploading", defaultMessage: "Uploading photo" })}
            className="absolute inset-0 flex items-center justify-center">
            <Loader2 className="size-4 animate-spin text-ink" aria-hidden />
          </span>
        )}
        <button
          type="button"
          disabled={disabled}
          onClick={() => {
            slot.clear()
            requestAnimationFrame(() => document.getElementById("ai-video-attach")?.focus())
          }}
          aria-label={intl.formatMessage({ id: "ai_video.photo_remove", defaultMessage: "Remove {photo}" }, { photo: caption })}
          className={THUMB_REMOVE}
        >
          <X className="size-3" aria-hidden />
        </button>
      </span>
    </Captioned>
  )
}

/**
 * The reference videos ("make it like this"), from the library: up to the model's most and its
 * seconds together; each a tile with its ×. Only for a model that takes one; added by the bar's one "+".
 */
function ReferenceTile({ form, disabled }: { form: AiVideoFormController; disabled?: boolean }) {
  const intl = useIntl()
  const caption = intl.formatMessage({ id: "ai_video.reference_tile", defaultMessage: "Reference video" })
  return (
    <>
      {(form.pickedModel ? form.references : form.keptReferences).map((reference) => (
        <Captioned key={reference.id} caption={caption}>
          <span className={THUMB} data-testid="ai-video-reference">
            <ReferenceFace reference={reference} caption={caption} />
            <button
              type="button"
              disabled={disabled}
              onClick={() => form.removeReference(reference.id)}
              aria-label={intl.formatMessage({ id: "ai_video.photo_remove", defaultMessage: "Remove {photo}" }, { photo: caption })}
              className={THUMB_REMOVE}
            >
              <X className="size-3" aria-hidden />
            </button>
          </span>
        </Captioned>
      ))}
    </>
  )
}

/**
 * The reference audio: sounds the clip moves to — a beat, a voice — from the library, up to the
 * model's most and 15 s together; each a tile with its play and ×. Only for a model that takes it; added by the
 * bar's one "+".
 */
function ReferenceAudioTile({ form, disabled }: { form: AiVideoFormController; disabled?: boolean }) {
  const intl = useIntl()
  const caption = intl.formatMessage({ id: "ai_video.reference_audio_tile", defaultMessage: "Audio" })
  return (
    <>
      {(form.pickedModel ? form.referenceAudios : form.keptReferenceAudios).map((audio) => (
        <Captioned key={audio.id} caption={caption}>
          <span className={THUMB} data-testid="ai-video-reference-audio">
            <AudioTileFace name={audio.name} durationSeconds={audio.seconds} size="strip" />
            {audio.url && (
              // Above the length tag: a 64px tile has no room for both in its middle.
              <span className="pointer-events-none absolute inset-0 grid place-items-center pb-5">
                <AudioTilePlay src={audio.url} name={audio.name} durationSeconds={audio.seconds} className="pointer-events-auto" />
              </span>
            )}
            <button
              type="button"
              disabled={disabled}
              onClick={() => form.removeReferenceAudio(audio.id)}
              aria-label={intl.formatMessage({ id: "ai_video.photo_remove", defaultMessage: "Remove {photo}" }, { photo: audio.name || caption })}
              className={THUMB_REMOVE}
            >
              <X className="size-3" aria-hidden />
            </button>
          </span>
        </Captioned>
      ))}
    </>
  )
}

/**
 * The reference photos: what appears in the clip — a logo, a product — from the device or
 * the library, images only, up to the model's most; each a thumb with its ×. Only for a model whose catalogue
 * entry takes them; added by the bar's one "+".
 */
function ReferencePhotosTile({ form, disabled }: { form: AiVideoFormController; disabled?: boolean }) {
  const intl = useIntl()
  const photos = form.referencePhotos
  return (
    <>
      {photos.tiles.map((tile, i) => {
        const name = intl.formatMessage({ id: "ai_video.reference_photo_n", defaultMessage: "Reference {n}" }, { n: i + 1 })
        return (
          <Captioned key={tile.key} caption={name}>
            <span className={cn(THUMB, tile.error && "ring-1 ring-inset ring-block/60")} data-testid="ai-video-reference-photo">
              {/* eslint-disable-next-line @next/next/no-img-element -- a local blob or a stored photo */}
              {tile.url && <img src={tile.url} alt={name} className={cn("size-full object-cover", tile.uploading && "opacity-60")} />}
              {tile.uploading && (
                <span role="progressbar" aria-label={intl.formatMessage({ id: "ai_video.photo_uploading", defaultMessage: "Uploading photo" })}
                  className="absolute inset-0 flex items-center justify-center">
                  <Loader2 className="size-4 animate-spin text-ink" aria-hidden />
                </span>
              )}
              <button
                type="button"
                disabled={disabled}
                onClick={() => photos.drop(tile.key)}
                aria-label={intl.formatMessage({ id: "ai_video.photo_remove", defaultMessage: "Remove {photo}" }, { photo: name })}
                className={THUMB_REMOVE}
              >
                <X className="size-3" aria-hidden />
              </button>
            </span>
          </Captioned>
        )
      })}
    </>
  )
}

type FileKind = "photo" | "video" | "audio"

const kindOf = (mime: string): FileKind | null =>
  ALLOWED_IMAGE_TYPES.includes(mime) ? "photo" : ALLOWED_VIDEO_TYPES.includes(mime) ? "video" : MODEL_AUDIO_TYPES.includes(mime) ? "audio" : null

/** A video or audio from the device on its way into Media, as a tile with a spinner. */
interface PendingFile {
  key: string
  name: string
}

/**
 * The bar's one "+" (as the chat's: "…"): photos, videos and MP3/WAV audio
 * from the device or the library, each put where the chosen model takes it — photos the start and end frames, or
 * its reference photos once the clip has a reference video, audio or more photos than frames (a frame would drop
 * them); a video the reference video; audio the reference audio. Each tile's caption says which.
 */
function useBarAttach(form: AiVideoFormController) {
  const intl = useIntl()
  const [pending, setPending] = useState<PendingFile[]>([])
  // An upload ends after renders: its checks read the form as it is then.
  const latest = useRef(form)
  useEffect(() => { latest.current = form })
  const model = form.pickedModel
  const takes: Record<FileKind, boolean> = {
    photo: true,
    video: form.takesReference,
    audio: form.takesReferenceAudio,
  }
  const refused = (kind: FileKind) => intl.formatMessage(
    { id: "ai_video.attach_kind_refused", defaultMessage: "{model} can't use {kind, select, video {a video} audio {audio} other {a photo}} here." },
    { model: model?.label ?? "", kind },
  )
  const tooMany = (dropped: number) => toast.warning(intl.formatMessage(
    { id: "ai_video.attach_too_many", defaultMessage: "{dropped, plural, one {# file wasn't added} other {# files weren't added}}: {model} takes no more." },
    { dropped, model: model?.label ?? "" },
  ))

  /** A reference video or audio puts the clip in reference mode: its frames become reference photos where it takes them. */
  const referenceMode = (f: AiVideoFormController) => { if (f.takesReferencePhotos) f.framesToReferences() }

  const addPhotos = (items: { file?: File; picked?: AiVideoPickedPhoto }[]) => {
    const f = latest.current
    const free = [f.start, ...(f.takesEnd ? [f.end] : [])].filter((slot) => !slot.url)
    const references = f.references.length > 0 || f.referenceAudios.length > 0 || f.referencePhotos.tiles.length > 0
    const toReferences = f.takesReferencePhotos && (references || items.length > free.length)
    if (toReferences) {
      const moved = f.framesToReferences()
      const room = Math.max(0, f.maxReferencePhotos - f.referencePhotos.tiles.length - moved)
      const kept = items.slice(0, room)
      const files = kept.flatMap((i) => (i.file ? [i.file] : []))
      const picks = kept.flatMap((i) => (i.picked ? [i.picked] : []))
      if (files.length) f.referencePhotos.addFiles(files)
      if (picks.length) f.referencePhotos.pick(picks)
      if (items.length > kept.length) tooMany(items.length - kept.length)
      return
    }
    items.slice(0, free.length).forEach((item, i) => {
      if (item.file) free[i].setFile(item.file)
      else if (item.picked) free[i].pick(item.picked)
    })
    if (items.length > free.length) tooMany(items.length - free.length)
  }

  const addVideo = (asset: Pick<MediaAsset, "id" | "url" | "duration_seconds" | "media_type">) => {
    const f = latest.current
    const refusal = referencePickRefusal(asset, f.pickedModel, intl, f.references, [])
    if (refusal) return void toast.warning(refusal)
    referenceMode(f)
    f.addReferences([assetReference(asset)])
  }

  const addAudio = (asset: Pick<MediaAsset, "id" | "url" | "file_name" | "duration_seconds" | "media_type" | "mime_type">) => {
    const f = latest.current
    const refusal = f.referenceAudios.length >= f.maxReferenceAudios
      ? intl.formatMessage({ id: "ai_video.attach_too_many", defaultMessage: "{dropped, plural, one {# file wasn't added} other {# files weren't added}}: {model} takes no more." }, { dropped: 1, model: f.pickedModel?.label ?? "" })
      : referenceAudioRefusal(asset, intl, audioSeconds(f.referenceAudios), f.referenceAudios.map((a) => a.id), f.pickedModel)
    if (refusal) return void toast.warning(refusal)
    referenceMode(f)
    f.addReferenceAudios([assetAudio(asset)])
  }

  /** A video or audio from the device goes into Media first: a reference is a Media file. */
  const upload = async (file: File, kind: "video" | "audio") => {
    const key = `${Date.now()}-${file.name}`
    setPending((now) => [...now, { key, name: file.name }])
    form.trackUpload(1)
    try {
      const { uploadLibraryFile } = await import("@/services/mediaLibrary")
      const asset = await uploadLibraryFile(file)
      if (kind === "video") addVideo(asset)
      else addAudio(asset)
    } catch (error) {
      toast.error(fileChangedText(error, intl) ?? intl.formatMessage({ id: "media_library.upload_failed", defaultMessage: "Couldn't upload that file" }))
    } finally {
      setPending((now) => now.filter((p) => p.key !== key))
      latest.current.trackUpload(-1)
    }
  }

  const addFiles = (files: File[]) => {
    const photos: File[] = []
    for (const file of files) {
      const kind = kindOf(file.type)
      if (!kind || !takes[kind]) {
        toast.warning(kind ? refused(kind) : intl.formatMessage({ id: "ai_video.reference_audio_only", defaultMessage: "Pick an MP3 or a WAV file." }))
        continue
      }
      if (kind === "photo") photos.push(file)
      else void upload(file, kind)
    }
    if (photos.length) addPhotos(photos.map((file) => ({ file })))
  }

  const addAssets = (assets: MediaAsset[]) => {
    const photos = assets.filter((a) => a.media_type === "image")
    if (photos.length) addPhotos(photos.map((a) => ({ picked: { ref: { kind: "library" as const, id: a.id }, url: a.url } })))
    assets.filter((a) => a.media_type === "video").forEach(addVideo)
    assets.filter((a) => a.media_type === "audio").forEach(addAudio)
  }

  /** The library's rule for one more file beside those picked: a kind the model takes, a reference's own checks. */
  const refusePick = (picked: MediaAsset[], next: MediaAsset): string | null => {
    if (next.media_type === "video") return takes.video
      ? referencePickRefusal(next, model, intl, form.references, picked.filter((a) => a.media_type === "video"))
      : refused("video")
    if (next.media_type === "audio") return takes.audio
      ? referenceAudioRefusal(next, intl, audioSeconds(form.referenceAudios) + picked.reduce((sum, a) => sum + (a.media_type === "audio" ? a.duration_seconds ?? 0 : 0), 0), form.referenceAudios.map((a) => a.id), model)
      : refused("audio")
    return takes.photo ? null : refused("photo")
  }

  const accept = [...(takes.photo ? ALLOWED_IMAGE_TYPES : []), ...(takes.video ? ALLOWED_VIDEO_TYPES : []), ...(takes.audio ? MODEL_AUDIO_TYPES : [])]
  const parts = model ? [
    intl.formatMessage({ id: "chat.video_attach_hint.start", defaultMessage: "a start frame" }),
    ...(takesEndFrame(model) ? [intl.formatMessage({ id: "chat.video_attach_hint.end", defaultMessage: "an end frame" })] : []),
    ...(form.takesReferencePhotos ? [intl.formatMessage({ id: "chat.video_attach_hint.photos", defaultMessage: "photos of a character or product" })] : []),
    ...(takes.video ? [intl.formatMessage({ id: "chat.video_attach_hint.video", defaultMessage: "a video whose motion to follow" })] : []),
    ...(takes.audio ? [intl.formatMessage({ id: "chat.video_attach_hint.audio", defaultMessage: "music (MP3 or WAV)" })] : []),
  ] : []
  const hint = !model
    ? intl.formatMessage({ id: "ai_video.attach_pick_model", defaultMessage: "Pick a model above to add files" })
    : parts.length
      ? intl.formatMessage({ id: "ai_video.attach_hint", defaultMessage: "{model} takes {parts}." }, { model: model.label, parts: intl.formatList(parts, { type: "disjunction" }) })
      : refused("photo")
  return { pending, addFiles, addAssets, refusePick, accept, hint, open: !!model && accept.length > 0 }
}

/** The "+" itself: the device or the library, with a line saying what the chosen model takes. */
function AttachAnyTile({ attach, disabled }: { attach: ReturnType<typeof useBarAttach>; disabled?: boolean }) {
  const intl = useIntl()
  const fileRef = useRef<HTMLInputElement>(null)
  const [libraryOpen, setLibraryOpen] = useState(false)
  const label = intl.formatMessage({ id: "ai_video.attach_any", defaultMessage: "Add photos, videos or audio" })
  return (
    <Captioned caption={intl.formatMessage({ id: "ai_video.attach_caption", defaultMessage: "Add" })}>
      {attach.open ? (
        <AttachMenu
          id="ai-video-attach"
          label={label}
          hint={attach.hint}
          disabled={disabled}
          onDevice={() => fileRef.current?.click()}
          onLibrary={() => setLibraryOpen(true)}
          testIds={{ trigger: "ai-video-attach", device: "ai-video-attach-device", library: "ai-video-attach-library" }}
        />
      ) : (
        <Hint content={attach.hint}>
          <span className="inline-flex" tabIndex={0}>
            <AttachMenu id="ai-video-attach" label={label} disabled onDevice={() => {}} onLibrary={() => {}}
              testIds={{ trigger: "ai-video-attach", device: "ai-video-attach-device", library: "ai-video-attach-library" }} />
          </span>
        </Hint>
      )}
      <input
        ref={fileRef}
        type="file"
        accept={attach.accept.join(",")}
        multiple
        className="hidden"
        data-testid="ai-video-attach-input"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          const files = Array.from(e.target.files ?? [])
          e.target.value = ""
          if (files.length) attach.addFiles(files)
        }}
      />
      {libraryOpen && (
        <MediaLibraryDialog
          open
          onOpenChange={setLibraryOpen}
          maxSelect={10}
          allowVideoPick
          refusePick={attach.refusePick}
          onPicked={attach.addAssets}
        />
      )}
    </Captioned>
  )
}

/** A device video or audio still uploading into Media. */
function PendingTile({ file }: { file: PendingFile }) {
  const intl = useIntl()
  return (
    <Captioned caption={file.name}>
      <span className={THUMB} role="progressbar" aria-label={intl.formatMessage({ id: "ai_video.file_uploading", defaultMessage: "Uploading {name}" }, { name: file.name })}>
        <span className="absolute inset-0 flex items-center justify-center">
          <Loader2 className="size-4 animate-spin text-ink" aria-hidden />
        </span>
      </span>
    </Captioned>
  )
}

interface VideoPromptBarProps {
  form: AiVideoFormController
  catalogue: AiVideoModels | null
  disabled: boolean
  /** The video skills the clip follows. */
  skills: DialogSkills
  /** The big button on the right: Generate · up to N credits, or what takes its place. */
  action: ReactNode
}

/**
 * The prompt bar: the attached files, each captioned with
 * what it is for — Start, and End only where the model takes one; Reference video only where it takes a video;
 * Reference photos where it puts a photo into the clip; Audio where it follows a sound — then the one
 * "+", beside the words; under them the elements and Skills; on the right the Generate button with its price. The model and its settings are
 * picked in the window above it, not here.
 */
export function VideoPromptBar({ form, catalogue, disabled, skills, action }: VideoPromptBarProps) {
  const intl = useIntl()
  const promptRef = useRef<HTMLTextAreaElement>(null)
  // The elements, as the image window's: @name items in the words (the server reads them).
  const elements = useComposerElements(true, { message: form.prompt, setMessage: form.setPrompt })
  // The picked model's own bound (its card's `prompt_max`), else the catalogue's.
  const max = form.pickedModel?.prompt_max ?? catalogue?.prompt_max ?? 2000
  const aspect = form.choice?.aspect ?? "9:16"
  const startCaption = intl.formatMessage({ id: "ai_video.frame_start", defaultMessage: "Start" })
  const endCaption = intl.formatMessage({ id: "ai_video.frame_end", defaultMessage: "End" })
  const attach = useBarAttach(form)
  const model = form.pickedModel
  const error = (form.start.error ?? (form.takesEnd ? form.end.error : null))?.error
    ?? (form.takesReferencePhotos ? form.referencePhotos.tiles.find((t) => t.error)?.error : null)

  return (
    <div className={PROMPT_BAR} data-testid="ai-video-bar">
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        <div className="flex min-w-0 items-start gap-2.5">
          {/* The files wrap under each other past half the bar, so the words keep their room. */}
          <div className="flex max-w-[55%] shrink-0 flex-wrap items-start gap-2.5">
          {form.start.url && <FrameThumb slot={form.start} caption={startCaption} aspect={aspect} disabled={disabled} testId="ai-video-start" />}
          {(form.takesEnd || !model) && form.end.url && <FrameThumb slot={form.end} caption={endCaption} aspect={aspect} disabled={disabled} testId="ai-video-end" />}
          {/* With no model picked, every file stays in sight: none is lost, each goes where the next model takes it. */}
          {(form.takesReferencePhotos || !model) && <ReferencePhotosTile form={form} disabled={disabled} />}
          {(form.takesReference || !model) && <ReferenceTile form={form} disabled={disabled} />}
          {(form.takesReferenceAudio || !model) && <ReferenceAudioTile form={form} disabled={disabled} />}
          {attach.pending.map((file) => <PendingTile key={file.key} file={file} />)}
          <AttachAnyTile attach={attach} disabled={disabled} />
          </div>
          <PromptWords
            textareaRef={promptRef}
            elements={elements}
            id="ai-video-prompt"
            testId="ai-video-prompt"
            label={intl.formatMessage({ id: "ai_video.prompt_label", defaultMessage: "What should happen?" })}
            value={form.prompt}
            onChange={form.setPrompt}
            max={max}
            disabled={disabled}
            placeholder={intl.formatMessage({ id: "ai_video.prompt_placeholder_bar", defaultMessage: "Describe the video" })}
          />
        </div>
        {error && <p className="text-xs text-block-text" role="alert">{error}</p>}
        <PromptTools
          elements={elements}
          skills={skills}
          skillsHint={intl.formatMessage({ id: "ai_video.skills_hint", defaultMessage: "Saved instructions this video follows" })}
          note={intl.formatMessage({ id: "ai_video.element_hint", defaultMessage: "Use your elements with @name." })}
          count={form.prompt.length}
          max={max}
          disabled={disabled}
        />
      </div>
      <div className="flex shrink-0 md:w-48 [&>*]:w-full">{action}</div>
    </div>
  )
}
