"use client"

import { useRef, useState, type ReactNode } from "react"
import { AlertCircle, Loader2, MessageSquare, RotateCcw, X } from "lucide-react"
import { useIntl } from "react-intl"

import { MediaLibraryDialog } from "@/components/media/MediaLibraryDialog"
import type { DialogSkills } from "@/components/skills/useDialogSkills"
import { Hint } from "@/components/ui/tooltip"
import { ALLOWED_IMAGE_TYPES } from "@/lib/mediaTypes"
import { cn } from "@/lib/utils"
import type { ChatPhoto } from "@/types/session"

import { AttachMenu, Captioned, PROMPT_BAR, PromptTools, PromptWords, THUMB, THUMB_REMOVE } from "./promptBar"
import type { AiImageFormController, AiImagePickedPhoto } from "./useAiImageForm"

const ACCEPT = ALLOWED_IMAGE_TYPES.join(",")
const NUMBER = "pointer-events-none absolute bottom-1 left-1 rounded-[4px] bg-background/90 px-1 font-mono text-[9px] leading-4 text-ink"

interface AiImagePromptBarProps {
  form: AiImageFormController
  promptMax: number
  disabled: boolean
  /** The chat's numbered photos ("From this chat"); none outside a chat. */
  chatPhotos?: ChatPhoto[]
  /** The image skills the generation follows. */
  skills: DialogSkills
  /** The big button on the right: Generate · up to N credits, or what takes its place. */
  action: ReactNode
}

/**
 * The Generate image window's prompt bar (as the video window's): the
 * photos to start from (at most the model's 3, elements images counted) and the "+" — from the
 * device, the library or this chat — beside the words; under them the elements and Skills, the
 * `@name` hint and the count; on the right Generate with its price.
 */
export function AiImagePromptBar({ form, promptMax, disabled, chatPhotos = [], skills, action }: AiImagePromptBarProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const promptRef = useRef<HTMLTextAreaElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const [libraryOpen, setLibraryOpen] = useState(false)
  const [chatOpen, setChatOpen] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const { uploads, picked, photos, room, maxPhotos } = form
  const pickedIds = new Set(picked.map((photo) => photo.ref.id))
  const tooMany = formatMessage(
    { id: "ai_image.photos_too_many", defaultMessage: "At most {max} photos — the rest were not added." },
    { max: maxPhotos },
  )
  const removeLabel = formatMessage({ id: "chat.attach.remove", defaultMessage: "Remove photo" })
  const full = formatMessage(
    { id: "ai_image.photos_full", defaultMessage: "{max} photos is the most — remove one to add another." },
    { max: maxPhotos },
  )
  const elementLabel = formatMessage({ id: "settings.tabs.elements", defaultMessage: "Elements" })
  const photoCaption = (i: number) => formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n: i + 1 })
  const photoName = (photo: AiImagePickedPhoto) => (photo.n
    ? formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n: photo.n })
    : formatMessage({ id: "ai_image.photo_from_post", defaultMessage: "Post image" }))
  const chatChoices: AiImagePickedPhoto[] = chatPhotos.flatMap((photo) => (
    photo.url ? [{ ref: { kind: "chat_photo" as const, id: photo.id }, url: photo.url, n: photo.n ?? null }] : []
  ))
  const failed = uploads.items.filter((item) => item.status === "error")
  // A removed tile hands focus to the "+", which stays (or to the words once the row is full).
  const focusAttach = () => requestAnimationFrame(() => (document.getElementById("ai-image-attach") ?? promptRef.current)?.focus())

  const addFiles = (files: File[]) => {
    setNotice(files.length > room ? tooMany : null)
    if (room > 0) uploads.addFiles(files.slice(0, room))
  }

  const editing = form.editing
  return (
    <div className={PROMPT_BAR} data-testid="ai-image-bar">
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        {chatOpen && room > 0 && (
          <div className="rounded-xl bg-glass-chip p-2" data-testid="ai-image-photo-picker">
            <div className="flex items-center justify-between pb-1.5">
              <span className="text-xs text-dim">{formatMessage({ id: "chat.attach.from_chat", defaultMessage: "From this chat" })}</span>
              <button
                type="button"
                onClick={() => {
                  setChatOpen(false)
                  focusAttach()
                }}
                aria-label={formatMessage({ id: "ai_image.close_picker", defaultMessage: "Close" })}
                className="tap-target cursor-pointer text-dim hover:text-ink"
              >
                <X className="size-3.5" aria-hidden />
              </button>
            </div>
            <ul className="grid grid-cols-6 gap-1.5 sm:grid-cols-8">
              {chatChoices.map((photo) => (
                <li key={photo.ref.id} className="relative aspect-square">
                  <button
                    type="button"
                    disabled={pickedIds.has(photo.ref.id)}
                    onClick={() => {
                      form.pick(photo)
                      setChatOpen(false)
                      focusAttach()
                    }}
                    aria-label={formatMessage({ id: "chat.attach.add_photo_n", defaultMessage: "Add {photo}" }, { photo: photoName(photo) })}
                    className="block size-full cursor-pointer overflow-hidden rounded-lg bg-line2 disabled:cursor-default disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element -- a stored photo, shown as it is */}
                    <img src={photo.url ?? ""} alt={photoName(photo)} loading="lazy" className="size-full object-cover" />
                  </button>
                  {photo.n ? <span className={NUMBER}>{photo.n}</span> : null}
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="flex min-w-0 items-start gap-2.5">
          {/* The photos wrap under each other past half the bar, so the words keep their room (as the video window's). */}
          <div className="flex max-w-[55%] shrink-0 flex-wrap items-start gap-2.5">
          <ul className="contents" data-testid="ai-image-photos">
            {photos.map((entry, i) => {
              if (entry.kind === "picked") {
                const photo = entry.photo
                return (
                  <li className="shrink-0" key={`p:${photo.ref.id}`} data-testid="ai-image-photo">
                    <Captioned caption={photoCaption(i)}>
                      <span className={THUMB}>
                        {/* eslint-disable-next-line @next/next/no-img-element -- a stored photo, shown as it is */}
                        {photo.url ? <img src={photo.url} alt={photoName(photo)} className="size-full object-cover" /> : null}
                        {photo.n ? <span className={NUMBER}>{photo.n}</span> : null}
                        <button
                          type="button" disabled={disabled} aria-label={removeLabel} className={THUMB_REMOVE}
                          onClick={() => {
                            form.unpick(photo.ref.id)
                            focusAttach()
                          }}
                        >
                          <X className="size-3" aria-hidden />
                        </button>
                      </span>
                    </Captioned>
                  </li>
                )
              }
              const item = entry.item
              return (
                <li className="shrink-0" key={`u:${item.key}`} data-testid="ai-image-photo" data-status={item.status}>
                  <Captioned caption={photoCaption(i)}>
                    <span className={cn(THUMB, item.status === "error" && "ring-1 ring-inset ring-block/60")}>
                      {item.previewUrl && item.status !== "error" ? (
                        // eslint-disable-next-line @next/next/no-img-element -- a local blob or a storage URL
                        <img src={item.previewUrl} alt={item.name} className={cn("size-full object-cover", item.status !== "ready" && "opacity-60")} />
                      ) : null}
                      {item.status === "uploading" && (
                        <span className="absolute inset-0 flex items-center justify-center" role="progressbar" aria-label={formatMessage(
                          { id: "chat.attach.uploading", defaultMessage: "Uploading {percent}%" }, { percent: item.progress },
                        )}>
                          <Loader2 className="size-4 animate-spin text-ink" aria-hidden />
                        </span>
                      )}
                      {item.status === "error" && (
                        <span className="absolute bottom-1 left-1 text-block-text"><AlertCircle className="size-4" aria-hidden /></span>
                      )}
                      <button
                        type="button" disabled={disabled} aria-label={removeLabel} className={THUMB_REMOVE}
                        onClick={() => {
                          uploads.remove(item.key)
                          focusAttach()
                        }}
                      >
                        <X className="size-3" aria-hidden />
                      </button>
                    </span>
                  </Captioned>
                </li>
              )
            })}
            {/* Elements images the words call in: counted with the photos, removed with their @name. */}
            {form.extraElementImages.map((image) => (
              <li className="shrink-0" key={image.assetId} data-testid="ai-image-element-photo">
                <Captioned caption={elementLabel}>
                  <span className={THUMB}>
                    {/* eslint-disable-next-line @next/next/no-img-element -- the library file sent by the server */}
                    <img src={image.url ?? ""} alt={image.altText ?? ""} className="size-full object-cover" />
                  </span>
                </Captioned>
              </li>
            ))}
          </ul>
          <Captioned caption={formatMessage({ id: "ai_image.add_photo", defaultMessage: "Add photo" })}>
            <AttachMenu
              id="ai-image-attach"
              label={formatMessage({ id: "ai_image.add_photo", defaultMessage: "Add photo" })}
              disabled={disabled || room === 0}
              onDevice={() => fileRef.current?.click()}
              onLibrary={() => setLibraryOpen(true)}
              extra={chatChoices.length > 0 ? [{
                key: "chat", label: formatMessage({ id: "chat.attach.from_chat", defaultMessage: "From this chat" }),
                icon: <MessageSquare />, onSelect: () => setChatOpen(true), testId: "ai-image-photo-chat",
              }] : []}
              testIds={{ trigger: "ai-image-add-photo", device: "ai-image-photo-device", library: "ai-image-photo-library", menu: "ai-image-photo-sources" }}
              // Full, the button is dead: its reason sits on a focusable span around it.
              wrap={(trigger) => (
                <Hint content={room === 0 ? full : null}>
                  <span className="inline-flex" tabIndex={room === 0 ? 0 : undefined}>{trigger}</span>
                </Hint>
              )}
            />
          </Captioned>
          </div>
          <PromptWords
            textareaRef={promptRef}
            elements={form.elements}
            id="ai-image-prompt"
            testId="ai-image-prompt"
            label={editing
              ? formatMessage({ id: "ai_image.prompt_label_edit", defaultMessage: "What to change?" })
              : formatMessage({ id: "ai_image.prompt_label", defaultMessage: "What should the image show?" })}
            value={form.prompt}
            onChange={form.setPrompt}
            max={promptMax}
            disabled={disabled}
            placeholder={editing
              ? formatMessage({ id: "ai_image.prompt_placeholder_edit", defaultMessage: "Make the background darker, keep the person as is" })
              : formatMessage({ id: "ai_image.prompt_placeholder", defaultMessage: "A cup of coffee on a wooden desk, or: an image that fits this post" })}
          />
        </div>

        {(failed.length > 0 || notice || room === 0) && (
          <ul className="space-y-1 px-1 text-xs" role="alert">
            {failed.map((item) => (
              <li key={item.key} className="flex flex-wrap items-center gap-x-2 text-block-text">
                <span className="min-w-0 [overflow-wrap:anywhere]">{item.error}</span>
                {item.retryable && (
                  <button type="button" onClick={() => uploads.retry(item.key)} className="tap-target inline-flex cursor-pointer items-center gap-1 font-medium text-ink hover:underline">
                    <RotateCcw className="size-3" aria-hidden />
                    {formatMessage({ id: "chat.attach.retry", defaultMessage: "Retry" })}
                  </button>
                )}
              </li>
            ))}
            {notice && <li className="text-block-text">{notice}</li>}
            {room === 0 && !notice && <li className="text-dim" data-testid="ai-image-photos-full">{full}</li>}
          </ul>
        )}

        <PromptTools
          elements={form.elements}
          skills={skills}
          skillsHint={formatMessage({ id: "ai_image.skills_hint", defaultMessage: "Saved instructions this image follows" })}
          note={form.photoCount > 0
            ? <span data-testid="ai-image-photos-note">{formatMessage({ id: "ai_image.photos_note", defaultMessage: "Photos go to the chosen model with your words." })}</span>
            : formatMessage({ id: "ai_image.element_hint", defaultMessage: "Use your elements with @name." })}
          count={form.prompt.length}
          max={promptMax}
          disabled={disabled}
        />
      </div>
      <div className="flex shrink-0 md:w-48 [&>*]:w-full">{action}</div>

      <input
        ref={fileRef}
        type="file"
        multiple
        accept={ACCEPT}
        className="hidden"
        data-testid="ai-image-photo-input"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          const files = Array.from(e.target.files ?? [])
          e.target.value = ""
          if (files.length) addFiles(files)
        }}
      />
      {libraryOpen && (
        <MediaLibraryDialog
          open
          onOpenChange={setLibraryOpen}
          maxSelect={Math.max(1, room)}
          onPicked={(assets) => {
            setNotice(assets.length > room ? tooMany : null)
            uploads.addFromLibrary(assets.slice(0, room))
          }}
        />
      )}
    </div>
  )
}
