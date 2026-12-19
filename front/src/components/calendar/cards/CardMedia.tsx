"use client";
import { useRef, useState } from "react";
import { Play } from "lucide-react";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";
import type { CalendarMedia } from "@/types/calendar";
import { AudioTileFace } from "@/components/media/audio";
import { DEFAULT_PRESET, clampRatio, formatDuration, layoutMedia, placeholderRatio } from "@/components/post/media/mediaLayout";

/** "0:08", "1:02:05": a video's length on its poster (the post media engine's). */
export { formatDuration } from "@/components/post/media/mediaLayout";

const TAG = "pointer-events-none absolute rounded bg-black/65 px-1 font-mono text-[9.5px] font-semibold leading-[15px] text-white";

/**
 * One tile: an image, or a video's own first frame under a play glyph and its length; a GIF tagged. Portrait media sits
 * centred whole over a blurred copy of itself — never stretched, never cut to
 * a face's chin.
 */
function MediaTile({
  media,
  tags = true,
  cover = false,
  small = false,
  className,
}: {
  media: CalendarMedia;
  tags?: boolean;
  /** Marks a TikTok photo delivery's cover where it sits in the delivered order. */
  cover?: boolean;
  /** A thumbnail: a smaller play glyph. */
  small?: boolean;
  className?: string;
}) {
  const intl = useIntl();
  const known = media.width && media.height ? media.height > media.width * 1.1 : null;
  const [loadedPortrait, setLoadedPortrait] = useState<boolean | null>(null);
  const portrait = known ?? loadedPortrait ?? false;
  const video = media.mediaType === "video";
  const src = video ? undefined : media.url;
  const fit = portrait ? "object-contain" : "object-cover";
  const canvasRef = useRef<HTMLCanvasElement>(null);
  if (media.mediaType === "audio") {
    // No picture: the sound mark (and its length where there is room); the card opens the post, so no play here.
    return (
      <div className={cn("relative overflow-hidden bg-mass", className)}>
        <AudioTileFace name={media.name || intl.formatMessage({ id: "audio.kind", defaultMessage: "Audio" })}
          durationSeconds={tags ? media.durationSeconds : null} size={small || !tags ? "mark" : "strip"} />
      </div>
    );
  }
  // A portrait video: its own first frame, drawn small and blurred behind it.
  const paintBackdrop = (el: HTMLVideoElement) => {
    const canvas = canvasRef.current;
    if (!canvas || !el.videoWidth) return;
    try {
      canvas.width = 24;
      canvas.height = Math.max(1, Math.round((24 * el.videoHeight) / el.videoWidth));
      canvas.getContext("2d")?.drawImage(el, 0, 0, canvas.width, canvas.height);
    } catch {
      // No frame to paint: the plain box stays.
    }
  };
  const visual = src ? (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={src}
      alt=""
      loading="lazy"
      decoding="async"
      draggable={false}
      onLoad={(e) => {
        const img = e.currentTarget;
        if (img.naturalWidth) setLoadedPortrait(img.naturalHeight > img.naturalWidth * 1.1);
      }}
      className={cn("relative size-full", fit)}
    />
  ) : (
    <video
      src={`${media.url}#t=${media.coverTimestampMs ? media.coverTimestampMs / 1000 : 0.001}`}
      muted
      playsInline
      preload="metadata"
      onLoadedMetadata={(e) => {
        const el = e.currentTarget;
        if (el.videoWidth) setLoadedPortrait(el.videoHeight > el.videoWidth * 1.1);
      }}
      onLoadedData={(e) => paintBackdrop(e.currentTarget)}
      className={cn("relative size-full", fit)}
    />
  );
  return (
    <div className={cn("relative overflow-hidden bg-mass", className)}>
      {portrait && src && (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={src} alt="" aria-hidden className="absolute inset-0 size-full scale-110 object-cover opacity-60 blur-md" />
      )}
      {!src && <canvas ref={canvasRef} aria-hidden className={cn("absolute inset-0 size-full scale-125 opacity-70 blur-xl", !portrait && "hidden")} />}
      {visual}
      {video && (
        <span className="pointer-events-none absolute inset-0 grid place-items-center">
          <span className={cn("grid place-items-center rounded-full bg-black/55", small ? "size-3.5" : "size-6")}>
            <Play className={cn("ml-px text-white", small ? "size-2" : "size-3")} fill="currentColor" />
          </span>
        </span>
      )}
      {tags && video && media.durationSeconds ? (
        <span data-testid="card-media-duration" className={cn(TAG, "bottom-1 right-1")}>
          {formatDuration(media.durationSeconds)}
        </span>
      ) : null}
      {tags && media.gif && (
        <span data-testid="card-media-gif" className={cn(TAG, "bottom-1 left-1")}>
          {intl.formatMessage({ id: "calendar.card.gif", defaultMessage: "GIF" })}
        </span>
      )}
      {cover && (
        <span data-testid="card-media-cover" className={cn(TAG, "left-1 top-1 font-sans")}>
          {intl.formatMessage({ id: "calendar.card.cover", defaultMessage: "Cover" })}
        </span>
      )}
    </div>
  );
}

/** A cell's one item: its shape, held between 4:5 and 2:1, never taller than the cell allows. */
const SINGLE_MIN = 4 / 5;
const SINGLE_MAX = 2;

/**
 * A card's media block: one item at its own shape (held
 * between 4:5 and 2:1, capped low for a cell; portrait media centred whole
 * over a blur), several as the posts' mosaic (`mediaLayout`: two side by
 * side, a tall one and two stacked, 2×2) in a 16:10 box whose last tile
 * reads "+N" for the rest. A TikTok photo delivery's cover tile reads "Cover".
 */
export function CardMediaBlock({ media, className }: { media: CalendarMedia[]; className?: string }) {
  const intl = useIntl();
  const n = media.length;
  const ratios = media.map((m) => (m.width && m.height ? m.width / m.height : placeholderRatio(m.mediaType)));
  if (n === 1) {
    return (
      <div
        data-testid="card-media"
        data-count={1}
        className={cn("relative max-h-52 w-full overflow-hidden bg-line2", className)}
        style={{ aspectRatio: String(clampRatio(ratios[0], SINGLE_MIN, SINGLE_MAX)) }}
      >
        <MediaTile media={media[0]} className="size-full" />
      </div>
    );
  }
  const layout = layoutMedia(DEFAULT_PRESET, ratios);
  if (!layout || layout.mode !== "grid") return null;
  const last = layout.tiles.length - 1;
  return (
    <div
      data-testid="card-media"
      data-count={n}
      className={cn("grid aspect-[16/10] w-full gap-px overflow-hidden bg-line2", className)}
      style={{
        gridTemplateColumns: layout.columns.map((c) => `minmax(0, ${c}fr)`).join(" "),
        gridTemplateRows: layout.rows.map((r) => `minmax(0, ${r}fr)`).join(" "),
      }}
    >
      {layout.tiles.map((t, i) => {
        const m = media[t.index];
        const more = layout.more > 0 && i === last;
        return (
          <div
            key={`${m.url}-${t.index}`}
            className="relative min-h-0 min-w-0"
            style={{ gridColumn: `${t.col} / span ${t.colSpan}`, gridRow: `${t.row} / span ${t.rowSpan}` }}
          >
            <MediaTile
              media={m}
              tags={m.mediaType !== "audio" && (n <= 2 || m.mediaType === "video" || !!m.gif)}
              cover={!!m.cover && !more}
              className="size-full"
            />
            {more && (
              <span
                data-testid="card-media-more"
                className="pointer-events-none absolute inset-0 grid place-items-center bg-black/50 font-mono text-sm font-semibold text-white"
              >
                {intl.formatMessage({ id: "calendar.card.more_media", defaultMessage: "+{count}" }, { count: layout.more })}
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** A compact row's thumbnail: the first tile, with how many there are. */
export function CardMediaThumb({ media, className }: { media: CalendarMedia[]; className?: string }) {
  const first = media[0];
  return (
    <div data-testid="card-media" data-count={media.length} className={cn("relative shrink-0 overflow-hidden rounded", className)}>
      <MediaTile media={first} tags={false} small className="size-full" />
      {media.length > 1 && (
        <span className="pointer-events-none absolute bottom-0 right-0 rounded-tl bg-black/65 px-0.5 font-mono text-[8px] font-semibold leading-[11px] text-white">
          {media.length}
        </span>
      )}
    </div>
  );
}
