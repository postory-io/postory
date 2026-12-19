"use client"

import { useEffect, useRef, useState, type ComponentProps, type CSSProperties, type MouseEvent, type ReactNode } from "react"
import { ImageOff, Play } from "lucide-react"
import { useIntl } from "react-intl"
import { AudioTileFace, AudioTilePlay } from "@/components/media/audio"
import { VideoPlayer } from "@/components/ui/video-player"
import { cn } from "@/lib/utils"
import type { PostMedia } from "@/types/post"
import { useAutoplayVideos, useExampleLoading, useVideoNear } from "./autoplayVideos"
import { formatDuration } from "./mediaLayout"

/** What a tile draws: a post's attachment, or any file shaped like one. */
export type TileMedia = Pick<PostMedia, "publicUrl" | "mediaType" | "mimeType">
  & Partial<Pick<PostMedia, "altText" | "fileName" | "durationSeconds">>

export interface MediaTileProps {
  item: TileMedia
  /** cover: fill the box, cropping; contain: the whole item over a blurred copy of itself. */
  fit?: "cover" | "contain"
  /**
   * A video plays here (a post's one video): its midpoint frame under a play
   * mark, as the networks' feeds show it, and the controls once it plays;
   * else it shows its midpoint frame.
   */
  player?: boolean
  /** The ▶ mark, a video's length, a GIF's tag. */
  badges?: boolean
  /** A thumbnail: a smaller ▶ and no length. */
  small?: boolean
  /** The still a video tile shows, in seconds from its start (default: its midpoint, as the media library shows it). */
  frameAt?: number
  /** contain only: the blurred copy behind the item (default); off, plain black bars (an Instagram reel). */
  backdrop?: boolean
  /** A video's own still from its network (an imported X post's thumbnail): shown in place of its first frame. */
  poster?: string
  /** Opens the item (the lightbox); the tile becomes a button. */
  onOpen?: (e: MouseEvent<HTMLButtonElement>) => void
  /**
   * The tile carries the composer's top control row (44px touch zones on a phone, the 24px hover row at top-1 on
   * sm+): the ▶ keeps below that row (pushed down only as far as it must, shrunk on a short tile), so a tap on it
   * opens the video, never a move; on a tile too narrow for both the moved ▶ and the length (under 8rem), the
   * length goes at every width, as on a thumbnail.
   */
  controls?: boolean
  /** The file failed to load (the approval page holds Allow then). */
  onError?: () => void
  className?: string
  style?: CSSProperties
  children?: ReactNode
}

const TAG = "pointer-events-none absolute rounded bg-black/65 px-1 font-mono text-[10px] font-semibold leading-4 text-white"

/** A video's first frame as a tile paints it: `#t=` makes the browser show it without a poster. */
export function firstFrameSrc(url: string, at = 0.001): string {
  return url.includes("#") ? url : `${url}#t=${at}`
}

/**
 * One photo or video of a post, filling its box. A video tile
 * is its midpoint frame under ▶ and its length; a post's one video is a player.
 * Contained media sit over a blurred copy of their own picture, so a 9:16
 * video in a wide box reads as the networks show it, never as black bars.
 * A 1px inset ring keeps a white photo from melting into the card.
 */
export function MediaTile({
  item,
  fit = "cover",
  player: asPlayer = false,
  badges = true,
  small = false,
  frameAt,
  backdrop = true,
  poster,
  onOpen,
  controls = false,
  onError,
  className,
  style,
  children,
}: MediaTileProps) {
  const { formatMessage } = useIntl()
  // On a page of playing examples (`AutoplayVideosContext`) a post's one video plays muted in view like the rest,
  // never a still waiting under a play mark.
  const examples = useAutoplayVideos()
  const loading = useExampleLoading()
  const frameRef = useRef<HTMLDivElement>(null)
  const near = useVideoNear(frameRef)
  const player = asPlayer && !examples
  // A player waits under its play mark; the browser's controls come once it plays.
  const [started, setStarted] = useState<{ source: string; poster?: string } | null>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const videoRef = useRef<HTMLVideoElement>(null)
  const video = item.mediaType === "video"
  const audio = item.mediaType === "audio"
  const live = player && started?.source === item.publicUrl
  // The still a video was drawn with. A cover that arrives (or goes) later gets a new <video>: swapping the
  // source of a loaded one failed it for good (a YouTube cover set from the chat). Once it
  // plays, it stays the element it is.
  const face = live ? started?.poster : poster
  const drawn = `${item.publicUrl} ${video && face ? "cover" : "frame"}`
  const [brokenDrawn, setBrokenDrawn] = useState<string | null>(null)
  const broken = brokenDrawn === drawn
  const autoplay = examples && video
  useEffect(() => {
    const el = videoRef.current
    if (!autoplay || !near || !el || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) el.play()?.catch?.(() => {})
      else el.pause()
    }, { threshold: 0.4 })
    observer.observe(el)
    return () => observer.disconnect()
  }, [autoplay, near, item.publicUrl])
  // The still: the caller's second, else the midpoint (a 30 s video at 15 s) — the library's length, else the file's own once its metadata loads.
  const known = item.durationSeconds && item.durationSeconds > 0 ? item.durationSeconds / 2 : undefined
  const still = frameAt ?? known
  const seekMidpoint = (el: HTMLVideoElement) => {
    if (still === undefined && !face && !live && !autoplay && Number.isFinite(el.duration) && el.currentTime < 0.01) el.currentTime = el.duration / 2
  }
  const gif = item.mediaType === "image" && item.mimeType === "image/gif"
  const contain = fit === "contain"
  const blur = contain && backdrop
  const fail = () => {
    setBrokenDrawn(drawn)
    onError?.()
  }
  // The blurred backdrop of a contained video: its own still drawn
  // small on a canvas (no second download; a cross-origin frame still paints).
  const paintBackdrop = (el: HTMLVideoElement) => {
    const canvas = canvasRef.current
    if (!canvas || !el.videoWidth) return
    try {
      canvas.width = 32
      canvas.height = Math.max(1, Math.round((32 * el.videoHeight) / el.videoWidth))
      canvas.getContext("2d")?.drawImage(el, 0, 0, canvas.width, canvas.height)
    } catch {
      // No frame to paint: the dark box stays.
    }
  }
  const alt = item.altText || formatMessage({ id: "composer.media.image_alt", defaultMessage: "Attached image" })
  // A shared post's files carry no name: the tile still says what it opens.
  const openName = item.fileName || (video ? formatMessage({ id: "composer.media.video_alt", defaultMessage: "Attached video" })
    : audio ? formatMessage({ id: "composer.media.audio_alt", defaultMessage: "Attached audio" }) : alt)

  let visual: ReactNode
  if (broken) {
    visual = (
      <span className="absolute inset-0 grid place-items-center text-muted-foreground">
        <ImageOff className="size-5" aria-hidden />
      </span>
    )
  } else if (audio) {
    // No picture to show: the sound mark and its length; the play sits over it (below), a sibling of the open button.
    visual = <AudioTileFace name={openName} durationSeconds={item.durationSeconds} size={small ? "mark" : "strip"} />
  } else if (video) {
    const videoProps: ComponentProps<"video"> & { "data-testid": string } = {
      ref: videoRef,
      "data-testid": "media-video",
      src: !near ? undefined : face ? item.publicUrl : firstFrameSrc(item.publicUrl, autoplay ? 0.1 : still),
      poster: face,
      muted: !live,
      loop: autoplay || undefined,
      playsInline: true,
      preload: "metadata",
      controls: live,
      tabIndex: player ? (live ? 0 : -1) : undefined,
      onLoadedMetadata: (event) => seekMidpoint(event.currentTarget),
      onLoadedData: blur ? (event) => paintBackdrop(event.currentTarget) : undefined,
      onSeeked: blur ? (event) => paintBackdrop(event.currentTarget) : undefined,
      onError: fail,
      className: cn("relative block size-full", contain ? "object-contain" : "object-cover"),
    }
    visual = (
      <>
        {blur && (
          <canvas ref={canvasRef} aria-hidden className="absolute inset-0 size-full scale-125 object-cover opacity-70 blur-2xl" />
        )}
        {player ? (
          <VideoPlayer
            key={drawn}
            {...videoProps}
            wrapperClassName="size-full"
            initialPlayTestId="media-play"
            playLabel={formatMessage({ id: "composer.media.play_video", defaultMessage: "Play {name}" }, { name: openName })}
            onBeforePlay={(element) => {
              // Only the first play leaves the midpoint still. Pause/resume keeps its position.
              if (!live) {
                element.currentTime = 0
                element.muted = false
              }
            }}
            onPlay={() => setStarted((previous) => previous?.source === item.publicUrl ? previous : { source: item.publicUrl, poster })}
          />
        ) : <video key={drawn} {...videoProps} />}
      </>
    )
  } else {
    visual = (
      <>
        {blur && (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={item.publicUrl} alt="" aria-hidden loading={loading} draggable={false} className="absolute inset-0 size-full scale-125 object-cover opacity-70 blur-2xl" />
        )}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          data-testid="media-image"
          src={item.publicUrl}
          alt={alt}
          loading={loading}
          draggable={false}
          decoding="async"
          onError={fail}
          className={cn("relative block size-full", contain ? "object-contain" : "object-cover")}
        />
      </>
    )
  }

  const marks = badges && !broken && (
    <>
      {video && !player && !autoplay && (
        // A size container: a tile's ▶ shrinks to fit a box shorter than it (controls shortens the box).
        <span
          aria-hidden
          className={cn(
            "pointer-events-none absolute inset-0 grid place-items-center [container-type:size]",
            // Pushed down by (2 × row bottom + 40px) − tile height, capped at the row's bottom: phone row 44px,
            // desktop row 28px (+2px gap).
            controls && "max-sm:top-[clamp(0px,calc(8rem-100%),2.75rem)] sm:top-[clamp(0px,calc(6.25rem-100%),1.875rem)]",
          )}
        >
          <span className={cn("grid place-items-center rounded-full bg-black/55", small ? "size-5" : player ? "size-14" : "size-[min(2.5rem,calc(100cqh-0.5rem))]")}>
            <Play className={cn("ml-0.5 fill-white text-white", small ? "size-2.5" : player ? "size-7" : "size-[min(1.25rem,calc(50cqh-0.25rem))]")} />
          </span>
        </span>
      )}
      {video && !live && !small && !autoplay && item.durationSeconds ? (
        <span data-testid="media-duration" className={cn(TAG, "bottom-1.5 right-1.5", controls && "@max-[8rem]:hidden")}>
          {formatDuration(item.durationSeconds)}
        </span>
      ) : null}
      {gif && !small && (
        <span data-testid="media-gif" className={cn(TAG, "bottom-1.5 right-1.5")}>
          {formatMessage({ id: "composer.media.gif_badge", defaultMessage: "GIF" })}
        </span>
      )}
    </>
  )

  return (
    <div
      ref={frameRef}
      className={cn("relative overflow-hidden", controls && "@container", video ? "bg-black" : "bg-muted", className)}
      style={style}
    >
      {onOpen && !player ? (
        // A button, so the preview opens from the keyboard and focus comes
        // back here when it closes; its outline is drawn inset.
        <button
          type="button"
          data-media-open=""
          onClick={onOpen}
          aria-label={formatMessage({ id: "composer.media.open_preview", defaultMessage: "Open preview of {name}" }, { name: openName })}
          aria-haspopup="dialog"
          className="absolute inset-0 block size-full cursor-pointer outline-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
        >
          {visual}
        </button>
      ) : (
        visual
      )}
      {marks}
      <span aria-hidden className="pointer-events-none absolute inset-0 rounded-[inherit] ring-1 ring-inset ring-black/10 dark:ring-white/10" />
      {audio && badges && !small && (
        // Where a video's ▶ sits, pushed below the composer's control row the same way.
        <span className={cn(
          "pointer-events-none absolute inset-0 grid place-items-center",
          controls && "max-sm:top-[clamp(0px,calc(8rem-100%),2.75rem)] sm:top-[clamp(0px,calc(6.25rem-100%),1.875rem)]",
        )}>
          <AudioTilePlay src={item.publicUrl} name={openName} durationSeconds={item.durationSeconds} className="pointer-events-auto" />
        </span>
      )}
      {children}
    </div>
  )
}
