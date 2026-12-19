"use client"

import { Children, forwardRef, isValidElement, useEffect, useImperativeHandle, useRef, useState, useSyncExternalStore, type ComponentProps, type CSSProperties } from "react"
import { useIntl } from "react-intl"

import { cn } from "@/lib/utils"
import { VideoPlayButton } from "./video-play-button"

/* iOS Safari draws a central button of its own over a video with `controls`, and no CSS hides it.
 * Only iOS WebKit knows -webkit-touch-callout. */
const isIosWebKit = () => window.CSS?.supports?.("-webkit-touch-callout", "none") ?? false
const subscribeNever = () => () => {}

/** How long what lies over a playing video stays after the last mouse move or tap: as the browser's own bar does. */
const AWAKE_MS = 3000

export interface VideoPlayerProps extends ComponentProps<"video"> {
  wrapperClassName?: string
  wrapperStyle?: CSSProperties
  /** Preparation that must stay inside the play gesture (a deferred source or midpoint preview). */
  onBeforePlay?: (video: HTMLVideoElement) => void
  playLabel?: string
  /** The post preview's initial start marker; later toggles use video-player-toggle. */
  initialPlayTestId?: string
  controlSize?: "compact" | "default"
  /** Stable media identity when its source is attached later by a lazy loader. */
  sourceKey?: string
}

/**
 * Native playback and transport controls, with one central Play/Pause: ours, persistent and keyboard
 * accessible. On iOS ours only starts the video, and the native controls take over from there.
 *
 * While it plays and nobody moves the mouse over it or taps it, its root carries `data-video-quiet`: the pause button
 * on a touch screen goes, and so does what a caller lays over the picture (`MediaRail`, `MediaNumber`).
 */
export const VideoPlayer = forwardRef<HTMLVideoElement, VideoPlayerProps>(function VideoPlayer({
  wrapperClassName, wrapperStyle, onBeforePlay, playLabel, initialPlayTestId, controlSize, sourceKey,
  children, src, onPlay, onPause, onEnded, onError, className, style, controls = true, ...props
}, forwardedRef) {
  const intl = useIntl()
  const videoRef = useRef<HTMLVideoElement>(null)
  useImperativeHandle(forwardedRef, () => videoRef.current!, [])
  const source = sourceKey ?? JSON.stringify([src, Children.toArray(children).map((child) =>
    isValidElement<ComponentProps<"source">>(child) ? [child.props.src, child.props.type, child.props.media] : null)])
  const [state, setState] = useState({ source, playing: false, started: false })
  const playing = state.source === source && state.playing
  const started = state.source === source && state.started
  const update = (next: boolean, didStart = false) => setState((previous) => ({
    source, playing: next, started: didStart || (previous.source === source && previous.started),
  }))

  const ios = useSyncExternalStore(subscribeNever, isIosWebKit, () => false)
  const nativeOnly = ios && controls && started

  const [awake, setAwake] = useState(false)
  const sleep = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(sleep.current), [])
  const wake = () => {
    clearTimeout(sleep.current)
    sleep.current = setTimeout(() => setAwake(false), AWAKE_MS)
    setAwake(true)
  }
  const quiet = playing && !awake

  const toggle = () => {
    const video = videoRef.current
    if (!video) return
    // Started by our button: the picture is clear at once, not after the delay.
    setAwake(false)
    if (!video.paused && !video.ended) {
      video.pause()
      return
    }
    try {
      onBeforePlay?.(video)
      // Safari requires this call in the originating gesture, before any await or effect.
      const request = video.play()
      void request?.catch(() => {
        // A refusal is recoverable: the same focused control offers Play again.
        if (video.paused) setState((previous) => previous.source === source ? { ...previous, playing: false } : previous)
      })
    } catch {
      update(false)
    }
  }

  return (
    <span
      data-video-player=""
      data-video-quiet={quiet ? "" : undefined}
      className={cn("group/vp relative block min-w-0 max-w-full", wrapperClassName)}
      style={wrapperStyle}
      onClick={(event) => event.stopPropagation()}
      onPointerUp={(event) => {
        // A tap on the picture (a scroll ends in pointercancel). Android Chrome keeps the tap's click for its own bar,
        // so there is no click to wait for; a moment later, or our button, back under the finger, takes the same tap.
        if (event.pointerType !== "touch" || event.target !== videoRef.current) return
        clearTimeout(sleep.current)
        sleep.current = setTimeout(wake, 100)
      }}
      onPointerMove={(event) => { if (event.pointerType !== "touch") wake() }}
      onPointerLeave={(event) => { if (event.pointerType !== "touch") setAwake(false) }}
      onDoubleClick={(event) => event.stopPropagation()}
      onPointerDown={(event) => event.stopPropagation()}
      onKeyDown={(event) => { if (event.key !== "Escape") event.stopPropagation() }}
    >
      <video
        {...props}
        ref={videoRef}
        src={src}
        controls={controls && (!ios || started)}
        className={className}
        style={style}
        onPlay={(event) => { update(true, true); onPlay?.(event) }}
        onPause={(event) => { update(false); onPause?.(event) }}
        onEnded={(event) => { update(false); onEnded?.(event) }}
        onError={(event) => { update(false); onError?.(event) }}
        onEmptied={(event) => { update(false); props.onEmptied?.(event) }}
      >
        {children}
      </video>
      {!nativeOnly && (
        <VideoPlayButton
          playing={playing}
          size={controlSize}
          data-testid={!started && initialPlayTestId ? initialPlayTestId : "video-player-toggle"}
          aria-label={playing
            ? intl.formatMessage({ id: "media.player.pause", defaultMessage: "Pause video" })
            : playLabel ?? intl.formatMessage({ id: "media.player.play", defaultMessage: "Play video" })}
          className={cn(
            "absolute left-1/2 -translate-x-1/2 -translate-y-1/2 transition-opacity",
            // Centred in the picture above the browser's bottom control bar (~56 px), not in the whole box.
            controls && (!ios || started) ? "top-[calc(50%-28px)]" : "top-1/2",
            // While playing, a mouse user does not see it, hovered or not (like YouTube); keyboard focus shows it.
            playing && "[@media(hover:hover)]:opacity-0 focus-visible:opacity-100",
            // On touch it goes too, and a tap on the picture brings it back for a moment, beside the browser's own bar.
            quiet && "[@media(hover:none)]:pointer-events-none [@media(hover:none)]:opacity-0",
          )}
          onClick={toggle}
        />
      )}
    </span>
  )
})
