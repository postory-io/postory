"use client"

import { useId, useState } from "react"
import type { IntlShape } from "react-intl"
import { useIntl } from "react-intl"
import { Images, Loader2, RotateCcw, Smartphone, X } from "lucide-react"

import { MediaLibraryDialog } from "@/components/media/MediaLibraryDialog"
import type { useLibraryUploads } from "@/components/media/useLibraryUploads"
import { formatDuration } from "@/components/post/media/mediaLayout"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Label } from "@/components/ui/label"
import { RiVoiceprintLine } from "@/components/ui/reactIconsSubset"
import { MODEL_AUDIO_TYPES } from "@/lib/mediaTypes"
import type { MediaAsset } from "@/services/mediaLibrary"
import { VOICE_SAMPLE_MAX_SECONDS, VOICE_SAMPLE_MIN_SECONDS, type ElementFile } from "@/types/elements"

import { ElementAudioTile } from "./ElementAudioTile"
import { ElementFilesViewer, viewableFiles } from "./ElementFilesViewer"
import { ElementImage } from "./ElementImage"

/** The server's slack over the longest sample (back/app/services/videos/models.py REFERENCE_SECONDS_SLACK). */
const SLACK_SECONDS = 0.05

/**
 * Why a Media file can't be a voice's sample (back/app/services/elements.py `_require_kinds`): it is no MP3 or WAV,
 * or its known length is outside 2–15 s (a length not read yet passes, as on the server); null: it can.
 */
export function voiceSampleRefusal(
  asset: Pick<MediaAsset, "media_type" | "mime_type" | "duration_seconds">,
  intl: IntlShape,
): string | null {
  if (asset.media_type !== "audio" || !MODEL_AUDIO_TYPES.includes(asset.mime_type ?? "")) {
    return intl.formatMessage({ id: "elements.voice.type", defaultMessage: "A voice sample is an MP3 or WAV audio file." })
  }
  const seconds = asset.duration_seconds
  if (seconds != null && seconds > 0 && (seconds < VOICE_SAMPLE_MIN_SECONDS || seconds > VOICE_SAMPLE_MAX_SECONDS + SLACK_SECONDS)) {
    return intl.formatMessage(
      { id: "elements.voice.length", defaultMessage: "A voice sample runs {least}–{most} seconds; this one is {length}." },
      { least: VOICE_SAMPLE_MIN_SECONDS, most: VOICE_SAMPLE_MAX_SECONDS, length: formatDuration(seconds) },
    )
  }
  return null
}

/** A picked file's length (s) from its metadata, or null when the browser can't read it. */
function audioSeconds(file: File): Promise<number | null> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const audio = new Audio()
    const done = (value: number | null) => {
      URL.revokeObjectURL(url)
      resolve(value)
    }
    audio.preload = "metadata"
    audio.onloadedmetadata = () => done(Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : null)
    audio.onerror = () => done(null)
    audio.src = url
  })
}

interface VoiceSampleFieldProps {
  files: ElementFile[]
  onChange: (files: ElementFile[]) => void
  uploads: ReturnType<typeof useLibraryUploads>
  /** A file picked in Media. */
  onPicked: (assets: MediaAsset[]) => void
  /** The server's refusal of the sample. */
  error?: string
  /** The device's file input, for a host that opens it at once (a Voice example). */
  fileRef: React.RefObject<HTMLInputElement | null>
  /** What sample this kind of element wants (``categoryPrompts``). */
  hint?: string
}

/**
 * A voice's files field: its one audio sample, played in place with its name and length and a ×,
 * or "Add voice sample" from the device (into Media) or from Media's audio. A click on the tile opens it in the viewer. A photo or video left from another
 * category shows with its × so it can go: a voice keeps none.
 */
export function VoiceSampleField({ files, onChange, uploads, onPicked, error, fileRef, hint }: VoiceSampleFieldProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const labelId = useId()
  const [libraryOpen, setLibraryOpen] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  // The file open in the viewer, its place among the files still in Media; null: none.
  const [viewing, setViewing] = useState<number | null>(null)

  const pending = uploads.items.filter((item) => item.status === "queued" || item.status === "uploading")
  const failed = uploads.items.filter((item) => item.status === "failed")
  const hasSample = files.some((file) => file.mediaType === "audio" && file.available)
  const room = !hasSample && pending.length === 0
  const onlyOne = formatMessage({ id: "elements.voice.one", defaultMessage: "A voice keeps one sample. Remove this one to add another." })

  const addFiles = async (picked: File[]) => {
    const audio = picked.filter((file) => MODEL_AUDIO_TYPES.includes(file.type))
    setNotice(audio.length < picked.length
      ? formatMessage({ id: "elements.voice.type", defaultMessage: "A voice sample is an MP3 or WAV audio file." })
      : audio.length > 1 ? onlyOne : null)
    if (!room || !audio.length) return
    // Its length read before the upload, as the library picker refuses; unreadable: the server decides.
    const seconds = await audioSeconds(audio[0])
    const refused = seconds == null ? null
      : voiceSampleRefusal({ media_type: "audio", mime_type: audio[0].type, duration_seconds: seconds }, intl)
    if (refused) {
      setNotice(refused)
      return
    }
    uploads.add(audio.slice(0, 1), null)
  }

  const remove = (file: ElementFile) => {
    setNotice(null)
    onChange(files.filter((other) => other.assetId !== file.assetId))
  }

  const removeButton = (file: ElementFile, name: string) => (
    <Button
      type="button"
      variant="ghost"
      size="icon-xs"
      onClick={() => remove(file)}
      aria-label={formatMessage({ id: "elements.voice.remove", defaultMessage: "Remove {name}" }, { name })}
      className="text-muted-foreground hover:text-ink"
      data-testid="element-voice-remove"
    >
      <X className="size-3.5" aria-hidden />
    </Button>
  )

  return (
    <div className="space-y-2" data-testid="element-voice-sample">
      <Label asChild>
        <span id={labelId}>
          {formatMessage({ id: "elements.voice.label", defaultMessage: "Voice sample" })}{" "}
          <span className="font-normal text-muted-foreground">
            {formatMessage(
              { id: "elements.voice.rule", defaultMessage: "One MP3 or WAV, {least}–{most} s" },
              { least: VOICE_SAMPLE_MIN_SECONDS, most: VOICE_SAMPLE_MAX_SECONDS },
            )}
          </span>
        </span>
      </Label>
      {hint && <p className="text-xs text-muted-foreground" data-testid="element-files-hint">{hint}</p>}
      {(files.length > 0 || pending.length > 0) && (
        <ul aria-labelledby={labelId} className="space-y-2">
          {files.map((file, i) => {
            const name = file.fileName || formatMessage({ id: "elements.images.nth", defaultMessage: "File {n}" }, { n: i + 1 })
            return (
              <li key={file.assetId} data-testid="element-voice-file" data-kind={file.mediaType ?? "gone"}>
                {file.mediaType === "audio" && file.available && file.url ? (
                  <ElementAudioTile src={file.url} name={name} durationSeconds={file.durationSeconds} action={removeButton(file, name)}
                    onOpen={() => setViewing(viewableFiles(files).findIndex((one) => one.assetId === file.assetId))}
                    openLabel={formatMessage({ id: "elements.voice.open", defaultMessage: "Open {name}" }, { name })} />
                ) : (
                  // A deleted sample, or a photo or video a voice can't keep: shown so its × takes it out.
                  <span className="flex h-14 w-full min-w-0 items-center gap-3 rounded-xl border border-line bg-card pr-3 pl-2.5">
                    <ElementImage image={file} fallbackAlt={name} className="size-9 shrink-0 rounded-md [&>svg]:size-4" />
                    <span className="min-w-0 flex-1 truncate text-sm text-muted-foreground">
                      {file.available ? name : formatMessage({ id: "elements.image.unavailable", defaultMessage: "File deleted from Media" })}
                    </span>
                    {removeButton(file, name)}
                  </span>
                )}
              </li>
            )
          })}
          {pending.map((item) => (
            <li key={item.key} className="flex h-14 items-center gap-3 rounded-xl border border-line2 bg-panel pr-3 pl-4" data-testid="element-voice-uploading">
              <Loader2 className="size-4 shrink-0 animate-spin text-dim" aria-hidden />
              <span className="min-w-0 flex-1 truncate text-sm text-muted-foreground">{item.name}</span>
              <span
                role="progressbar"
                aria-valuenow={item.progress}
                aria-label={formatMessage({ id: "chat.attach.uploading", defaultMessage: "Uploading {percent}%" }, { percent: item.progress })}
                className="shrink-0 text-xs tabular-nums text-dim"
              >
                {intl.formatNumber(item.progress / 100, { style: "percent" })}
              </span>
              <Button
                type="button"
                variant="ghost"
                size="icon-xs"
                onClick={() => uploads.cancel(item.key)}
                aria-label={formatMessage({ id: "elements.images.cancel", defaultMessage: "Cancel upload of {name}" }, { name: item.name })}
                className="text-muted-foreground hover:text-ink"
              >
                <X className="size-3.5" aria-hidden />
              </Button>
            </li>
          ))}
        </ul>
      )}
      {room && (
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="outline" size="sm" data-testid="element-add-voice">
              <RiVoiceprintLine className="size-4" aria-hidden />
              {formatMessage({ id: "elements.voice.add", defaultMessage: "Add voice sample" })}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            <DropdownMenuItem data-testid="element-voice-device" onSelect={() => fileRef.current?.click()}>
              <Smartphone className="size-4" aria-hidden />
              {formatMessage({ id: "chat.attach.from_device", defaultMessage: "From device" })}
            </DropdownMenuItem>
            <DropdownMenuItem data-testid="element-voice-library" onSelect={() => setLibraryOpen(true)}>
              <Images className="size-4" aria-hidden />
              {formatMessage({ id: "chat.attach.from_library", defaultMessage: "From library" })}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      {(error || notice || failed.length > 0) && (
        <ul className="space-y-1 text-xs text-block-text" role="alert" data-testid="element-images-error">
          {error && <li>{error}</li>}
          {notice && <li>{notice}</li>}
          {failed.map((item) => (
            <li key={item.key} className="flex flex-wrap items-center gap-x-3">
              <span className="min-w-0 [overflow-wrap:anywhere]">{item.error}</span>
              {item.retryable && (
                <button type="button" onClick={() => uploads.retry(item.key)} className="inline-flex cursor-pointer items-center gap-1 font-medium text-ink hover:underline">
                  <RotateCcw className="size-3" aria-hidden />
                  {formatMessage({ id: "chat.attach.retry", defaultMessage: "Retry" })}
                </button>
              )}
              <button type="button" onClick={() => uploads.remove(item.key)} className="cursor-pointer font-medium text-ink hover:underline">
                {formatMessage({ id: "elements.images.dismiss", defaultMessage: "Dismiss" })}
              </button>
            </li>
          ))}
        </ul>
      )}
      <input
        ref={fileRef}
        type="file"
        accept={[...MODEL_AUDIO_TYPES, ".mp3", ".wav"].join(",")}
        className="hidden"
        data-testid="element-voice-input"
        tabIndex={-1}
        aria-hidden
        onChange={(event) => {
          const picked = Array.from(event.target.files ?? [])
          event.target.value = ""
          if (picked.length) void addFiles(picked)
        }}
      />
      <ElementFilesViewer files={files} index={viewing} onIndexChange={setViewing} />
      {libraryOpen && (
        <MediaLibraryDialog
          open
          onOpenChange={setLibraryOpen}
          audioOnly
          maxSelect={1}
          refusePick={(picked, next) => voiceSampleRefusal(next, intl) ?? (picked.length >= 1 ? onlyOne : null)}
          onPicked={(assets) => {
            setNotice(null)
            onPicked(assets.slice(0, 1))
          }}
        />
      )}
    </div>
  )
}
