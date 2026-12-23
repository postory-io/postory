"use client"

import type { CSSProperties } from "react"
import { AlertTriangle } from "lucide-react"
import { useIntl } from "react-intl"
import { AccountAvatar } from "@/components/ui/account-avatar"
import { RemovedMediaNote } from "@/components/post/ExpiredMediaTile"
import { useFormatDelay } from "@/components/post/useFormatDelay"
import type { ThreadPreviewPart } from "@/components/post/ThreadPreview"
import { MediaTile } from "@/components/post/media/MediaTile"
import { usePictureTool } from "@/components/post/media/pictureTool"
import { cn } from "@/lib/utils"
import type { PostMedia } from "@/types/post"

/** The pieces the network cards share. */

/**
 * One attachment filling its box (`media/MediaTile`): a photo, or a video's
 * first frame under a play mark (a player where it stands alone); one the
 * media settings removed, a note saying so; another removed one (expired),
 * nothing — never a broken image.
 */
export function PreviewMediaItem({
  item,
  className,
  style,
  fit = "cover",
  player = false,
  frameAt,
  badges,
  backdrop,
}: {
  item: PostMedia
  className?: string
  style?: CSSProperties
  /** contain: the whole item over a blurred copy of itself (a 9:16 frame, a video). */
  fit?: "cover" | "contain"
  player?: boolean
  /** A video's still, seconds from its start (MediaTile). */
  frameAt?: number
  /** The ▶ mark and a video's length (MediaTile); off where the network's own chrome sits on the media. */
  badges?: boolean
  /** contain only: the blurred copy behind it (MediaTile); off, plain black bars. */
  backdrop?: boolean
}) {
  const tool = usePictureTool()
  if (item.status === "removed" && item.removedReason !== "retention") {
    return null
  }
  if (item.status === "removed") {
    return (
      <div
        data-testid="preview-media-removed"
        className={cn("flex flex-col items-center justify-center gap-2 bg-muted/50 p-4 text-center", className)}
        style={style}
      >
        <AlertTriangle className="size-5 text-muted-foreground" aria-hidden />
        <RemovedMediaNote item={item} />
      </div>
    )
  }
  const control = tool?.(item)
  return (
    <MediaTile item={item} fit={fit} player={player} frameAt={frameAt} badges={badges} backdrop={backdrop} className={cn(control && "group/picture", className)} style={style}>
      {control}
    </MediaTile>
  )
}

/** A comment part's tag: a finisher or the first comment; a later part has none. */
export function useCommentTag() {
  const intl = useIntl()
  return (kind: ThreadPreviewPart["kind"]): string | null => kind === "finisher"
    ? intl.formatMessage({ id: "composer.preview.finisher", defaultMessage: "Finisher" })
    : kind === "comment"
      ? intl.formatMessage({ id: "composer.preview.first_comment", defaultMessage: "First comment" })
      : null
}

interface PreviewCommentProps {
  part: ThreadPreviewPart
  name: string
  avatarUrl?: string | null
  /** `bubble`: the text in a rounded box (Facebook); `line`: name and text on one line (Instagram). */
  look: "bubble" | "line"
}

/** One later part or first comment, shown as a comment under the post. */
export function PreviewComment({ part, name, avatarUrl, look }: PreviewCommentProps) {
  const formatDelay = useFormatDelay()
  const intl = useIntl()
  const tag = useCommentTag()(part.kind)
  const meta = [
    tag,
    part.delaySeconds
      ? intl.formatMessage({ id: "composer.preview.delay_marker", defaultMessage: "{delay} later" }, { delay: formatDelay(part.delaySeconds) })
      : null,
  ].filter(Boolean).join(" · ")
  return (
    <div className="flex gap-2" data-testid="preview-comment" data-part-kind={part.kind ?? "thread"}>
      <AccountAvatar avatarUrl={avatarUrl} username={name} size={look === "bubble" ? 28 : 24} className="shrink-0" />
      <div className="min-w-0 flex-1">
        {look === "bubble" ? (
          <div className="inline-block max-w-full rounded-2xl bg-muted px-3 py-1.5">
            <p className="text-xs font-semibold text-foreground">{name}</p>
            <p className="whitespace-pre-wrap break-words text-sm text-foreground">{part.content}</p>
          </div>
        ) : (
          <p className="whitespace-pre-wrap break-words text-sm text-foreground">
            <span className="mr-1.5 font-semibold">{name}</span>
            {part.content}
          </p>
        )}
        {meta && <p className={cn("mt-0.5 text-[11px] text-muted-foreground", look === "bubble" && "px-3")}>{meta}</p>}
      </div>
    </div>
  )
}
