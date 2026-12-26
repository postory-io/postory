"use client";

import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { ArrowLeft, ArrowRight, ChevronLeft, ChevronRight, Trash2 } from "lucide-react";
import { useIntl } from "react-intl";

import { cn } from "@/lib/utils";
import { PreviewMediaItem } from "@/components/post/NetworkPreviewBits";
import { Hint } from "@/components/ui/tooltip";
import type { PostMedia } from "@/types/post";

import type { CarouselEdit } from "./types";

/** How far a drag must go, px, to turn the slide. */
const SWIPE = 40;
/** The browser's own bar at a playing video's foot, px: a drag there seeks, never turns the slide. */
const VIDEO_BAR = 64;

/**
 * Instagram's carousel: one full-bleed slide at a time, "1/5" at the top right (none for one),
 * arrows on a wider screen, a drag or swipe to turn, ←/→ while it has focus. Its
 * dots sit over its foot (`InstagramDots`, the caller's), so the index is the caller's.
 * Over the card's tap layer (`z-[1]`): a swipe turns the slide instead of opening the
 * prompt; a drag's click hands nothing over. A video plays in its slide, and stops when the slide turns.
 */
export function InstagramCarousel({
  slides,
  index,
  onIndex,
  ratio,
  fit = "cover",
  badges,
  backdrop,
  edit,
}: {
  slides: PostMedia[];
  index: number;
  onIndex: (index: number) => void;
  /** The frame's width / height: the first slide's shape held in the feed's range (4:5–1.91:1). */
  ratio: number;
  /** cover: each slide fills the frame, cropped, as the feed crops it; contain: whole (a reel on black, a story over a blur of itself). */
  fit?: "cover" | "contain";
  /** The ▶ mark and a video's length; off under a story's own chrome. */
  badges?: boolean;
  /** contain only: the blurred copy behind each slide (a story); off, plain black bars (a reel). */
  backdrop?: boolean;
  /** The host's controls on the shown slide: move it earlier or later (top left), remove it (beside the counter). */
  edit?: CarouselEdit;
}) {
  const intl = useIntl();
  const [dx, setDx] = useState(0);
  const start = useRef<number | null>(null);
  const dragged = useRef(false);
  const last = slides.length - 1;
  const go = (to: number) => onIndex(Math.max(0, Math.min(last, to)));

  const track = useRef<HTMLDivElement>(null);
  useEffect(() => {
    track.current?.querySelectorAll<HTMLVideoElement>("[inert] video").forEach((video) => video.pause());
  }, [index]);

  // On capture: the player keeps its own presses from the card, and a video slide is still swiped.
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    const target = e.target as Element;
    if (target.closest("button") || (e.pointerType === "mouse" && e.button !== 0)) return;
    if (target instanceof HTMLVideoElement && target.controls && target.getBoundingClientRect().bottom - e.clientY < VIDEO_BAR) return;
    start.current = e.clientX;
    dragged.current = false;
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (start.current === null) return;
    const d = e.clientX - start.current;
    if (!dragged.current && Math.abs(d) > 5) {
      dragged.current = true;
      e.currentTarget.setPointerCapture?.(e.pointerId);
    }
    if (dragged.current) setDx(d);
  };
  const onPointerEnd = (e: PointerEvent<HTMLDivElement>) => {
    if (start.current === null) return;
    const d = e.clientX - start.current;
    start.current = null;
    setDx(0);
    if (dragged.current && Math.abs(d) > SWIPE) go(index + (d < 0 ? 1 : -1));
  };
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "ArrowRight") go(index + 1);
    else if (e.key === "ArrowLeft") go(index - 1);
    else return;
    e.preventDefault();
  };

  const arrow = "tap-target absolute top-1/2 z-[2] flex size-7 -translate-y-1/2 items-center justify-center rounded-full bg-white/85 text-black shadow-sm transition-opacity hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white max-sm:hidden";

  return (
    <div
      data-testid="gallery-carousel"
      role="group"
      aria-roledescription="carousel"
      aria-label={intl.formatMessage(
        { id: "start.gallery.carousel.label", defaultMessage: "Carousel, slide {n} of {count}" },
        { n: index + 1, count: slides.length },
      )}
      tabIndex={0}
      onKeyDown={onKeyDown}
      onPointerDownCapture={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerEnd}
      onPointerCancel={onPointerEnd}
      onClickCapture={(e) => {
        // A drag's own click: no prompt handed over.
        if (dragged.current) {
          e.stopPropagation();
          dragged.current = false;
        }
      }}
      // Swiped as on Instagram, in measured pixels: the slides stay in one order in every language.
      dir="ltr"
      style={{ aspectRatio: String(ratio) }}
      className="relative z-[1] touch-pan-y select-none overflow-hidden bg-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
    >
      <div
        ref={track}
        className={cn(
          "flex h-full motion-reduce:transition-none",
          dx === 0 && "transition-transform duration-300 ease-out",
        )}
        style={{ transform: `translateX(calc(${-index * 100}% + ${dx}px))` }}
      >
        {slides.map((slide, i) => (
          <div key={slide.id} aria-hidden={i !== index} inert={i !== index} className="relative h-full w-full flex-none">
            {/* A video's still, until it plays, a second in: many open on a blank title frame. */}
            <PreviewMediaItem item={slide} className="size-full" fit={fit} player badges={badges} backdrop={backdrop} frameAt={slide.durationSeconds && slide.durationSeconds > 3 ? 1 : undefined} />
          </div>
        ))}
      </div>
      {edit && last > 0 && <SlideMove slides={slides} index={index} onIndex={onIndex} onReorder={edit.onReorder} />}
      {(last > 0 || edit) && (
        <span className="absolute right-3 top-3 z-[2] flex items-center gap-1.5">
          {edit && slides[index] && <SlideRemove mediaId={slides[index].id} onRemove={edit.onRemove} />}
          {last > 0 && (
            <span
              data-testid="gallery-carousel-counter"
              className="pointer-events-none rounded-full bg-black/60 px-2 py-0.5 text-[11.5px] font-medium tabular-nums text-white"
            >
              {index + 1}/{slides.length}
            </span>
          )}
        </span>
      )}
      {index > 0 && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            go(index - 1);
          }}
          aria-label={intl.formatMessage({ id: "composer.media.previous_image", defaultMessage: "Previous" })}
          className={cn(arrow, "left-2.5")}
        >
          <ChevronLeft aria-hidden className="size-4" strokeWidth={2.5} />
        </button>
      )}
      {index < last && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            go(index + 1);
          }}
          aria-label={intl.formatMessage({ id: "composer.media.next_image", defaultMessage: "Next" })}
          className={cn(arrow, "right-2.5")}
        >
          <ChevronRight aria-hidden className="size-4" strokeWidth={2.5} />
        </button>
      )}
    </div>
  );
}

const SLIDE_CONTROL =
  "flex size-7 pointer-coarse:size-9 cursor-pointer items-center justify-center text-white hover:bg-black/80 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-white disabled:cursor-not-allowed disabled:text-white/40 disabled:hover:bg-transparent";

/** The shown slide a place earlier or later, the view going with it: the pair at the slide's top left. */
function SlideMove({ slides, index, onIndex, onReorder }: { slides: PostMedia[]; index: number; onIndex: (index: number) => void; onReorder: CarouselEdit["onReorder"] }) {
  const intl = useIntl();
  const move = (by: -1 | 1) => {
    const to = index + by;
    if (to < 0 || to >= slides.length) return;
    const ids = slides.map((slide) => slide.id);
    [ids[index], ids[to]] = [ids[to], ids[index]];
    onIndex(to);
    void onReorder(ids);
  };
  const earlier = intl.formatMessage({ id: "carousel.edit.move_left", defaultMessage: "Move this slide left" });
  const later = intl.formatMessage({ id: "carousel.edit.move_right", defaultMessage: "Move this slide right" });
  return (
    <span data-testid="carousel-slide-move" className="absolute left-3 top-3 z-[2] flex overflow-hidden rounded-full bg-black/60 backdrop-blur-sm">
      <Hint content={earlier}>
        <button
          type="button"
          data-testid="carousel-slide-move-earlier"
          disabled={index === 0}
          onClick={(e) => { e.stopPropagation(); move(-1); }}
          aria-label={earlier}
          className={SLIDE_CONTROL}
        >
          <ArrowLeft aria-hidden className="size-3.5" strokeWidth={2.5} />
        </button>
      </Hint>
      <Hint content={later}>
        <button
          type="button"
          data-testid="carousel-slide-move-later"
          disabled={index === slides.length - 1}
          onClick={(e) => { e.stopPropagation(); move(1); }}
          aria-label={later}
          className={SLIDE_CONTROL}
        >
          <ArrowRight aria-hidden className="size-3.5" strokeWidth={2.5} />
        </button>
      </Hint>
    </span>
  );
}

/** The shown slide off the post: one press, shut till the remove has landed. */
function SlideRemove({ mediaId, onRemove }: { mediaId: string; onRemove: CarouselEdit["onRemove"] }) {
  const intl = useIntl();
  const [busy, setBusy] = useState(false);
  const label = intl.formatMessage({ id: "carousel.edit.remove", defaultMessage: "Remove this slide" });
  return (
    <Hint content={label}>
      <button
        type="button"
        data-testid="carousel-slide-remove"
        disabled={busy}
        onClick={async (e) => {
          e.stopPropagation();
          setBusy(true);
          try {
            await onRemove(mediaId);
          } finally {
            setBusy(false);
          }
        }}
        aria-label={label}
        className={cn(SLIDE_CONTROL, "rounded-full bg-black/60 backdrop-blur-sm")}
      >
        <Trash2 aria-hidden className="size-3.5" />
      </button>
    </Hint>
  );
}

/** Instagram's dots, over the slide's foot as instagram.com draws them (clear of the counts in the action row): the current one white. */
export function InstagramDots({ count, index }: { count: number; index: number }) {
  return (
    <span data-testid="gallery-carousel-dots" aria-hidden className="pointer-events-none absolute bottom-3 left-1/2 z-[2] flex -translate-x-1/2 gap-1">
      {Array.from({ length: count }, (_, i) => (
        <span
          key={i}
          data-current={i === index ? "true" : undefined}
          className={cn(
            "size-1.5 rounded-full shadow-[0_0_2px_rgba(0,0,0,0.4)] transition-colors motion-reduce:transition-none",
            i === index ? "bg-white" : "bg-white/50",
          )}
        />
      ))}
    </span>
  );
}
