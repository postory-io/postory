"use client"

import Link from "next/link"
import { useState } from "react"
import { AlertTriangle, Images, Loader2, Trash2, Upload } from "lucide-react"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Hint } from "@/components/ui/tooltip"
import { apiErrorText } from "@/lib/apiErrorText"
import { cn } from "@/lib/utils"
import { ApiError, isLimitError } from "@/services/api"
import { attachFromLibrary, type AttachedMedia } from "@/services/mediaLibrary"
import type { PartPlacement } from "@/services/media"
import type { PostMedia } from "@/types/post"

/**
 * Putting an expired attachment's library file back on its post: a fresh copy
 * lands beside it (part 1, as an upload — a thread's save places it on its
 * part) and the expired row goes.
 */
export interface LibraryRestore {
  postId: string | null
  ensurePostId?: () => Promise<string>
  sessionId?: string
  /** The thread part the restored copy goes on (part 1 when omitted). */
  placement?: PartPlacement
  onRestored: (media: AttachedMedia, expiredId: string) => void | Promise<void>
}

/**
 * What a removed attachment says: one the user's media auto-delete took
 * names it, with a link to Media settings; any other, that it expired.
 */
export function RemovedMediaNote({ item }: { item: PostMedia }) {
  const intl = useIntl()
  return item.removedReason === "retention" ? (
    <span className="text-xs text-muted-foreground" data-testid="media-retention-removed">
      {intl.formatMessage(
        { id: "composer.media.retention_removed", defaultMessage: "Deleted automatically by your media settings. <link>Change them in Media</link>." },
        { link: (chunks) => <Link href="/media-library?settings=1" className="underline underline-offset-2 hover:text-foreground">{chunks}</Link> },
      )}
    </span>
  ) : (
    <span className="text-xs text-muted-foreground">{intl.formatMessage({ id: "composer.media.expired", defaultMessage: "Media expired" })}</span>
  )
}

/**
 * The tile of an attachment whose file expired (a post holding
 * one is refused as media_unavailable). It offers every way out: Restore from
 * library while its library file lives, Re-upload, and Remove to go on without it.
 */
export function ExpiredMediaTile({
  item,
  onRemove,
  onReupload,
  restore,
  className,
}: {
  item: PostMedia
  onRemove?: (id: string) => void
  onReupload?: (id: string) => void
  restore?: LibraryRestore
  /** Its box in a media layout (it fills a tile there). */
  className?: string
}) {
  const intl = useIntl()
  const [restoring, setRestoring] = useState(false)
  // The library answered that the file is gone (deleted since): no second try.
  const [gone, setGone] = useState(false)

  const doRestore = async () => {
    if (!restore || !item.assetId) return
    setRestoring(true)
    try {
      const target = restore.postId ?? (await restore.ensurePostId?.()) ?? null
      if (!target) return
      const media = await attachFromLibrary(target, item.assetId, { sessionId: restore.sessionId, placement: restore.placement })
      analytics.capture("library_attach", { surface: "expired_restore", count: 1 })
      await restore.onRestored(media, item.id)
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        setGone(true)
        toast.error(intl.formatMessage({ id: "composer.media.restore_gone", defaultMessage: "That file is no longer in your library" }))
      } else if (!isLimitError(err)) {
        toast.error(intl.formatMessage({ id: "composer.media.restore_failed", defaultMessage: "Couldn't restore the file" }), {
          description: apiErrorText(err, intl),
        })
      }
    } finally {
      setRestoring(false)
    }
  }

  const actions = [
    restore && item.assetId && !gone
      ? { key: "restore", label: intl.formatMessage({ id: "composer.media.restore_from_library", defaultMessage: "Restore from library" }), icon: restoring ? <Loader2 className="size-3.5 animate-spin" /> : <Images className="size-3.5" />, run: () => void doRestore() }
      : null,
    onReupload
      ? { key: "reupload", label: intl.formatMessage({ id: "composer.media.reupload", defaultMessage: "Re-upload" }), icon: <Upload className="size-3.5" />, run: () => onReupload(item.id) }
      : null,
    onRemove
      ? { key: "remove", label: intl.formatMessage({ id: "composer.media.remove_expired", defaultMessage: "Remove" }), icon: <Trash2 className="size-3.5" />, run: () => onRemove(item.id) }
      : null,
  ].filter((a) => a !== null)

  // A short box (a mosaic's corner, under 100px) keeps a one-word note and icon
  // buttons whose label shows as a hint, so every way out stays in view.
  return (
    <div
      data-testid="media-expired"
      data-media-id={item.id}
      className={cn("relative flex items-center justify-center rounded-lg border-2 border-dashed border-muted-foreground/30 bg-muted/50 p-4 h-48 w-full flex-none [container-type:size]", className)}
    >
      <div className="flex max-w-full flex-col items-center gap-2 text-center [@container_(max-height:100px)]:gap-1">
        <AlertTriangle className="size-5 text-muted-foreground [@container_(max-height:100px)]:hidden" />
        <span className="[@container_(max-height:100px)]:hidden">
          <RemovedMediaNote item={item} />
        </span>
        <span className="hidden items-center gap-1 text-xs text-muted-foreground [@container_(max-height:100px)]:inline-flex">
          <AlertTriangle className="size-3.5" aria-hidden />
          {item.removedReason === "retention"
            ? intl.formatMessage({ id: "composer.media.retention_removed_short", defaultMessage: "Auto-deleted" })
            : intl.formatMessage({ id: "composer.media.expired_short", defaultMessage: "Expired" })}
        </span>
        <div className="flex flex-wrap justify-center gap-1">
          {actions.map((action) => (
            <Hint key={action.key} content={action.label} clipped>
              <Button
                variant="ghost"
                size="sm"
                onClick={action.run}
                disabled={restoring}
                aria-label={action.label}
                className="h-7 max-w-full gap-1 text-xs [@container_(max-height:100px)]:w-7 [@container_(max-height:100px)]:px-0"
              >
                {action.icon}
                <span className="truncate [@container_(max-height:100px)]:sr-only">{action.label}</span>
              </Button>
            </Hint>
          ))}
        </div>
      </div>
    </div>
  )
}
