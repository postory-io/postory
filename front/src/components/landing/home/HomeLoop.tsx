"use client";

import { Pause, Play } from "lucide-react";
import { useEffect, useRef, useState, type MouseEvent } from "react";
import { createPortal } from "react-dom";
import { useIntl } from "react-intl";

import { onSlowConnection } from "@/lib/slowConnection";

import type { LoopMedia } from "./homeMedia";

const PHONE = "(max-width: 640px)";

/** True on a phone-width viewport (false on the server and the first paint). */
function useNarrow() {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia(PHONE);
    const sync = () => setNarrow(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);
  return narrow;
}

/** Play; a refused autoplay (no user gesture yet, e.g. iOS Low Power) calls `refused`. */
function play(v: HTMLVideoElement, refused: () => void) {
  v.play().catch((err: unknown) => {
    if (err instanceof DOMException && err.name === "NotAllowedError") refused();
  });
}

/**
 * One home card's loop: a few seconds of a real capture, cut by the motion
 * designer into an animation, in a clean frame.
 *
 * - Lazy: nothing (poster included) is fetched until the frame is 400px from the
 *   viewport (`eager`: the poster at once); it plays while on screen and pauses off it.
 * - Muted, looping, inline; WebM first, then MP4; the WebP poster is the hold frame.
 * - A pause/play button in the frame's corner while the video is shown (WCAG
 *   2.2.2: every loop runs past 5 s). The visitor's pause holds: coming back
 *   into view never restarts it. A browser that refuses autoplay (iOS Low Power)
 *   shows it paused, so the button offers Play. Inside a linked card its click
 *   never follows the link. Where the loop is a clipped backdrop the button
 *   could not be seen or clicked in (the /app lead tile), the host passes
 *   `pauseHost`: the same button is portalled into that element of its own
 *   chrome (`null` while the host is not mounted yet: no button).
 * - Phones (≤640 css px): the loop's vertical cut (`media.mobile`, 9:16) when it is
 *   delivered, in a 9:16 frame — the wide app window is unreadable there.
 * - Reduced motion: the poster alone, never the video (and no button).
 * - A slow connection or Data Saver: paused on its poster, nothing of the video
 *   fetched until the visitor presses Play.
 * - A file not delivered yet leaves the frame calm and empty (`homeMedia` passes
 *   only files that exist), never a broken image or a drawn stand-in.
 */
/** WebKit, not Blink or Gecko: Safari on the Mac, and every browser on iOS. Client only (the video mounts once near). */
function webkitEngine(): boolean {
  const ua = navigator.userAgent;
  return /iPhone|iPad|iPod/.test(ua) || (/AppleWebKit/.test(ua) && !/Chrome|Chromium|Edg/.test(ua));
}

export function HomeLoop({
  media: wide,
  label,
  ratio: wideRatio,
  eager = false,
  alpha = false,
  pauseHost,
  onEnded,
}: {
  media: LoopMedia;
  label: string;
  /** "1/1": a brand hero's art (`hero-<slug>`, components/marketing/BrandHero.tsx). */
  ratio: "16/10" | "16/9" | "4/3" | "1/1";
  /** Near the fold: the poster is in the first HTML (fetched at high priority)
   *  and the video still starts only once the frame is in view. */
  eager?: boolean;
  /** A loop with transparency (a brand hero's art): WebKit (Safari, every iOS browser) shows VP9 webm without its
   *  alpha, so there the HEVC mp4 (hvc1 with alpha) goes first; Chromium and Firefox keep webm first. */
  alpha?: boolean;
  /** Absent: the button sits in the frame's corner. An element: it renders there instead. */
  pauseHost?: HTMLElement | null;
  /** Set: the video plays once and this is called at its end — true, the host moved on; false, it plays again. */
  onEnded?: () => boolean;
}) {
  const intl = useIntl();
  const narrow = useNarrow();
  const tall = narrow && wide.mobile ? wide.mobile : undefined;
  const media = tall ?? wide;
  // The server cannot know the width, so the phone cut's shape and poster are chosen by media query in the first
  // HTML: a phone used to fetch the wide poster, then swap it and grow the frame once the scripts ran.
  const phonePoster = eager ? wide.mobile?.poster : undefined;
  const frame = useRef<HTMLDivElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const [near, setNear] = useState(false);
  const [still, setStill] = useState(false);
  const [paused, setPaused] = useState(false);
  // The observer's callback is set up once, so it reads the pause through a ref.
  const pausedRef = useRef(false);
  const seen = useRef(false);
  const hasVideo = Boolean(media.webm || media.mp4);

  // Autoplay refused: show it paused, so the button offers Play.
  const refused = () => {
    pausedRef.current = true;
    setPaused(true);
  };

  useEffect(() => {
    const el = frame.current;
    if (!el) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setStill(window.matchMedia("(prefers-reduced-motion: reduce)").matches);
          setNear(true);
          if (!seen.current && onSlowConnection()) {
            pausedRef.current = true;
            setPaused(true);
          }
          seen.current = true;
        }
        const v = video.current;
        if (!v) return;
        if (entry.intersectionRatio > 0 && !pausedRef.current) play(v, refused);
        else v.pause();
      },
      { rootMargin: "400px 0px", threshold: [0, 0.01] },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Sources mount only when near, so the element has to be told to load them.
  useEffect(() => {
    const v = video.current;
    // load() fetches even under preload="none": a paused loop loads on Play.
    if (!near || !v || pausedRef.current) return;
    v.load();
    play(v, refused);
  }, [near, still, media.webm, media.mp4]);

  const toggle = (e: MouseEvent<HTMLButtonElement>) => {
    // The frame may sit inside a linked card: the button never follows the link.
    e.preventDefault();
    e.stopPropagation();
    const v = video.current;
    if (!v) return;
    pausedRef.current = !paused;
    setPaused(!paused);
    if (paused) v.play().catch(() => {});
    else v.pause();
  };

  const showVideo = near && hasVideo && !still;
  // Chrome can clear the native poster between load() and the first frame.
  // Keep the eager SSR image over the video during that handoff.
  const [playing, setPlaying] = useState<string>();
  const source = media.webm ?? media.mp4;
  const holdPoster = eager && showVideo && playing !== source;

  // In the frame: a 32px disc bottom left — on the mat beside the app window on a
  // wide frame, on the sidebar's empty foot on a phone (top right covered the
  // prompt, bottom right the send button). On a touch screen the button is 44px.
  const pauseButton = (
    <button
      type="button"
      onClick={toggle}
      aria-label={
        paused
          ? intl.formatMessage({ id: "loop.play", defaultMessage: "Play animation" })
          : intl.formatMessage({ id: "loop.pause", defaultMessage: "Pause animation" })
      }
      className={`group inline-flex size-11 cursor-pointer items-center justify-center rounded-full outline-none pointer-fine:size-8 ${
        pauseHost === undefined ? "absolute bottom-1.5 left-1.5 z-10 pointer-fine:bottom-3 pointer-fine:left-3" : "relative"
      }`}
    >
      <span className="inline-flex size-8 items-center justify-center rounded-full bg-[rgb(20_20_19/.62)] text-[rgb(255_255_255/.92)] opacity-80 shadow-[inset_0_0_0_1px_rgb(255_255_255/.14)] backdrop-blur-sm transition-[opacity,background-color] duration-150 group-hover:bg-[rgb(20_20_19/.82)] group-hover:opacity-100 group-focus-visible:opacity-100 group-focus-visible:outline-2 group-focus-visible:outline-offset-2 group-focus-visible:outline-[var(--spot)]">
        {paused ? (
          <Play aria-hidden="true" className="size-3.5 translate-x-px fill-current" />
        ) : (
          <Pause aria-hidden="true" className="size-3.5 fill-current" />
        )}
      </span>
    </button>
  );

  const poster = (src: string) => (
    // eslint-disable-next-line @next/next/no-img-element -- a fixed-size still the motion designer exports; next/image would re-encode it
    <img
      src={src}
      alt={holdPoster ? "" : label}
      style={holdPoster ? { position: "absolute", inset: 0, padding: "inherit", pointerEvents: "none" } : undefined}
      loading={eager ? "eager" : "lazy"}
      fetchPriority={eager ? "high" : undefined}
      decoding={eager ? "sync" : "async"}
    />
  );

  return (
    <div
      ref={frame}
      className={`hm-frame relative ${wide.mobile ? "[@media(max-width:640px)]:aspect-[9/16]!" : ""}`}
      style={{ aspectRatio: wideRatio }}
      data-empty={!media.poster && !hasVideo}
      data-tall={wide.mobile ? "" : undefined}
    >
      {showVideo ? (
        <video
          key={source}
          onPlaying={eager ? () => setPlaying(source) : undefined}
          ref={video}
          muted
          loop={!onEnded}
          onEnded={(e) => {
            if (onEnded && !onEnded()) play(e.currentTarget, refused);
          }}
          playsInline
          autoPlay={!paused}
          preload="none"
          poster={media.poster}
          aria-label={label}
        >
          {alpha && webkitEngine() && media.mp4 ? <source src={media.mp4} type='video/mp4; codecs="hvc1"' /> : null}
          {media.webm ? <source src={media.webm} type="video/webm" /> : null}
          {media.mp4 ? <source src={media.mp4} type="video/mp4" /> : null}
        </video>
      ) : null}
      {(!showVideo || holdPoster) && (near || eager) && media.poster ? (
        phonePoster ? (
          <picture className="contents">
            <source media={PHONE} srcSet={phonePoster} />
            {poster(wide.poster ?? phonePoster)}
          </picture>
        ) : (
          poster(media.poster)
        )
      ) : null}
      {showVideo && pauseHost === undefined ? pauseButton : null}
      {showVideo && pauseHost ? createPortal(pauseButton, pauseHost) : null}
    </div>
  );
}
