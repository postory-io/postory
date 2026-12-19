"use client"

import { useRef, useState } from "react"
import { ImageIcon, Images, Loader2, Upload, X } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { MediaLibraryDialog } from "@/components/media/MediaLibraryDialog"
import { failedActionText } from "@/lib/apiErrorText"
import { reportClientError } from "@/lib/reportClientError"
import { cn } from "@/lib/utils"
import { uploadLibraryFile, LibraryImageTooLarge, type MediaAsset } from "@/services/mediaLibrary"
import { COVER_MIMES, rememberCover, useCoverFile } from "@/components/post/youtubeCover"

interface CoverSettingInputProps {
  /** The library file's id the setting holds; null: no cover. */
  value: string | null
  onChange: (value: string | null) => void
  label: string
  disabled?: boolean
}

const isCoverType = (mime: string) => (COVER_MIMES as readonly string[]).includes(mime)

/**
 * A YouTube video's cover (the `cover` widget): a 16:9
 * thumbnail, Upload, From library and Remove. The file goes to the user's
 * library and the setting holds its id — never the post's shared media, so no
 * other ticked network gets it. JPEG or PNG only, as YouTube takes.
 */
export function CoverSettingInput({ value, onChange, label, disabled = false }: CoverSettingInputProps) {
  const intl = useIntl()
  const input = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  const [libraryOpen, setLibraryOpen] = useState(false)
  const cover = useCoverFile(value)
  const wrongType = intl.formatMessage({ id: "posts.platform_settings.cover_type", defaultMessage: "A YouTube cover must be a JPEG or PNG image." })

  const pick = (asset: Pick<MediaAsset, "id" | "url" | "file_name">) => {
    rememberCover(asset)
    onChange(asset.id)
  }

  const upload = async (file: File) => {
    if (!isCoverType(file.type)) {
      toast.error(wrongType)
      return
    }
    setUploading(true)
    try {
      pick(await uploadLibraryFile(file))
    } catch (error) {
      const failed = intl.formatMessage({ id: "posts.platform_settings.cover_upload_failed", defaultMessage: "Couldn't upload the cover — please try again" })
      if (error instanceof LibraryImageTooLarge) {
        toast.error(failed, { description: intl.formatMessage({ id: "posts.platform_settings.cover_too_large", defaultMessage: "This image is too large." }) })
      } else {
        reportClientError("upload youtube cover", error)
        const detail = failedActionText(error, intl, failed)
        toast.error(failed, { description: detail === failed ? undefined : detail })
      }
    } finally {
      setUploading(false)
    }
  }

  const busy = disabled || uploading
  return (
    <div data-testid="cover-setting" className="flex min-w-0 flex-wrap items-center gap-2 py-0.5">
      <div
        data-testid="cover-thumbnail"
        className={cn(
          "relative grid aspect-video w-28 shrink-0 place-items-center overflow-hidden rounded-md border border-border bg-muted",
          value && cover === null && "border-destructive/60",
        )}
      >
        {cover ? (
          // eslint-disable-next-line @next/next/no-img-element -- a library file's own URL
          <img src={cover.url} alt={label} className="absolute inset-0 size-full object-cover" />
        ) : value && cover === undefined ? (
          <Loader2 aria-hidden className="size-4 animate-spin text-muted-foreground" />
        ) : (
          <ImageIcon aria-hidden className="size-5 text-muted-foreground" />
        )}
      </div>
      <input
        ref={input}
        type="file"
        accept={COVER_MIMES.join(",")}
        className="hidden"
        data-testid="cover-file-input"
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ""
          if (file) void upload(file)
        }}
      />
      <div className="flex flex-wrap items-center gap-1.5">
        <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => input.current?.click()} data-testid="cover-upload">
          {uploading ? <Loader2 className="animate-spin" /> : <Upload />}
          {intl.formatMessage({ id: "posts.platform_settings.cover_upload", defaultMessage: "Upload" })}
        </Button>
        <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => setLibraryOpen(true)} data-testid="cover-library">
          <Images />
          {intl.formatMessage({ id: "composer.media.from_library", defaultMessage: "From library" })}
        </Button>
        {value && (
          <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => onChange(null)} data-testid="cover-remove"
            className="text-muted-foreground hover:text-foreground">
            <X />
            {intl.formatMessage({ id: "posts.platform_settings.cover_remove", defaultMessage: "Remove" })}
          </Button>
        )}
      </div>
      {libraryOpen && (
        <MediaLibraryDialog
          open
          onOpenChange={setLibraryOpen}
          maxSelect={1}
          refusePick={(_picked, next) => (next.media_type === "image" && isCoverType(next.mime_type) ? null : wrongType)}
          onPicked={(assets) => { if (assets[0]) pick(assets[0]) }}
        />
      )}
    </div>
  )
}
