"use client"

import { AlertCircle, Brush, X } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { useIntl } from "react-intl"

import { clock, VideoMakingFrame, videoMakingShare } from "@/components/chat/cards/VideoMakingFrame"
import { RiHdLine } from "@/components/ui/reactIconsSubset"

import { aiVideoFailureText, isVideoChange, UPSCALE_TARGET_LABEL, videoToolLabel } from "./aiVideoText"
import type { PendingUpscale } from "./useMediaUpscales"

/**
 * A 1080p copy being made, first in the Media grid where its file will land ("where do I see the
 * process?"): the clip it recreates faint behind the making frame, the upscaler at work, the time so far against
 * the usual one and a bar; failed, why — nothing charged — with a dismiss.
 */
export function UpscalePendingTile({ upscale, onDismiss }: { upscale: PendingUpscale; onDismiss: () => void }) {
  const intl = useIntl()
  const [now, setNow] = useState(() => Date.now())
  const failed = upscale.status === "failed"
  const tile = useRef<HTMLLIElement>(null)
  // Just started: brought into view, so the user sees where the new video will appear.
  useEffect(() => {
    if (Date.now() - upscale.startedAt < 5000) tile.current?.scrollIntoView({ behavior: "smooth", block: "nearest" })
  }, [upscale.startedAt])
  useEffect(() => {
    if (failed) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [failed])
  const seconds = Math.max(0, (now - upscale.startedAt) / 1000)
  const expected = upscale.expectedSeconds
  const share = videoMakingShare(seconds, expected)
  const model = videoToolLabel(upscale.model)
  // A Change video wears the same tile: its own words and mark.
  const changing = isVideoChange(upscale.model)
  const line = upscale.status === "finalizing"
    ? intl.formatMessage({ id: "ai_video.making.saving", defaultMessage: "Saving to {destination}…" },
      { destination: intl.formatMessage({ id: "ai_video.making.to_library", defaultMessage: "your library" }) })
    : seconds > expected * 1.2
      ? intl.formatMessage({ id: "ai_video.making.slow", defaultMessage: "Taking longer than usual — still working" })
      : changing
        ? intl.formatMessage({ id: "ai_video.change.tile_running", defaultMessage: "{model} is changing it" }, { model: model ?? "" })
        : intl.formatMessage({ id: "ai_video.upscale.tile_running", defaultMessage: "{model} is recreating it in 1080p" },
          { model: model ?? intl.formatMessage({ id: "ai_video.upscale.tile_model_any", defaultMessage: "The upscaler" }) })

  return (
    <li ref={tile} className="relative" data-testid="media-upscale-tile" data-status={upscale.status}>
      <div className="relative aspect-square w-full overflow-hidden rounded-xl bg-black text-white ring-1 ring-spot/60 ring-inset">
        {failed ? (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 p-4 text-center">
            <AlertCircle className="size-6 text-danger" aria-hidden />
            <span className="text-sm font-medium">
              {changing
                ? intl.formatMessage({ id: "ai_video.change.tile_failed", defaultMessage: "Couldn't change it" })
                : intl.formatMessage({ id: "ai_video.upscale.tile_failed", defaultMessage: "Couldn't recreate it in 1080p" })}
            </span>
            <span className="text-xs text-white/70" role="alert">{aiVideoFailureText(upscale.errorCode ?? "", intl)}</span>
          </div>
        ) : (
          <VideoMakingFrame videoUrl={upscale.sourceUrl} fill />
        )}
        <span className="absolute top-2 left-2 z-10 flex items-center gap-1 rounded-full bg-black/55 px-2 py-0.5 text-xs font-semibold backdrop-blur-sm">
          {changing ? (
            <>
              <Brush className="size-3.5 text-spot" aria-hidden />
              {intl.formatMessage({ id: "ai_video.change.action", defaultMessage: "Change" })}
            </>
          ) : (
            <>
              <RiHdLine className="size-3.5 text-spot" aria-hidden />
              {UPSCALE_TARGET_LABEL}
            </>
          )}
        </span>
        <button type="button" onClick={onDismiss} data-testid="media-upscale-tile-dismiss"
          aria-label={intl.formatMessage({ id: "ai_video.upscale.tile_dismiss", defaultMessage: "Hide this" })}
          className="tap-target absolute top-2 right-2 z-10 flex size-7 pointer-coarse:size-9 items-center justify-center rounded-full bg-black/50 text-white backdrop-blur-sm outline-none hover:bg-black/70 focus-visible:ring-2 focus-visible:ring-white/80">
          <X className="size-3.5" aria-hidden />
        </button>
        {!failed && (
          <div className="absolute inset-x-0 bottom-0 z-10 flex flex-col gap-1.5 bg-gradient-to-t from-black/80 via-black/50 to-transparent px-2.5 pt-8 pb-2.5">
            <span className="text-xs leading-4 font-medium" role="status" data-testid="media-upscale-tile-step">{line}</span>
            <span className="relative h-1 overflow-hidden rounded-full bg-white/20" aria-hidden>
              <span className="absolute inset-0 origin-left rounded-full bg-spot transition-transform duration-1000 ease-linear motion-reduce:transition-none"
                style={{ transform: `scaleX(${share})` }} data-testid="media-upscale-tile-bar" />
            </span>
            <span aria-hidden className="self-end font-mono text-[11px] text-white/70 tabular-nums">
              {clock(seconds * 1000)}{seconds < expected ? ` / ~${clock(expected * 1000)}` : ""}
            </span>
          </div>
        )}
      </div>
    </li>
  )
}
