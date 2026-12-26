"use client"

import { ArrowRight, Check, Clock, Film, Loader2 } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { useIntl, type IntlShape } from "react-intl"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { RiHdLine } from "@/components/ui/reactIconsSubset"
import { apiErrorText } from "@/lib/apiErrorText"
import { reportClientError } from "@/lib/reportClientError"
import { cn } from "@/lib/utils"
import { ApiError, isLimitError } from "@/services/api"
import {
  getUpscaleOptions,
  startUpscale,
  type AiVideoGeneration,
  type AiVideoReferenceRef,
  type AiVideoUpscaleOptions,
  type AiVideoUpscaler,
} from "@/services/aiVideos"
import { notifyCreditsSpent } from "@/services/usage"
import { getVideoMakerIcon } from "@/utils/referenceIcons"

import { aiVideoFailureText, aiVideoToolSummary, AI_VIDEO_START_REFUSALS, UPSCALE_TARGET_LABEL } from "./aiVideoText"
import { startLeftNothing } from "./useAiImageGeneration"
import { useAiVideoGeneration, videoStartLimits } from "./useAiVideoGeneration"
import { upscaleStartLabel, UpscalePriceTag } from "@/components/media/videoToolPrice"

/** "about 40 s", "about 5 min": an upscaler's usual time on this clip. */
export function upscaleTimeText(seconds: number, intl: IntlShape): string {
  if (seconds < 90) {
    return intl.formatMessage({ id: "ai_video.upscale.time_s", defaultMessage: "about {n} s" }, { n: Math.max(5, Math.round(seconds / 5) * 5) })
  }
  return intl.formatMessage({ id: "ai_video.upscale.time_min", defaultMessage: "about {n} min" }, { n: Math.round(seconds / 60) })
}

/** A badge's colour by the catalogue's `tone` (an upscaler card's); one this file has not heard of is neutral. */
const TONES: Record<string, string> = {
  sky: "bg-spot-2/15 text-spot-2-text",
  amber: "bg-wait/15 text-wait-text",
  violet: "bg-chart-4/15 text-chart-4",
  emerald: "bg-run/15 text-run-text",
  rose: "bg-block/12 text-block-text",
}
const NEUTRAL_TONE = "bg-foreground/[0.07] text-dim"

/** "480p" from a frame: its short side. */
const pLabel = (w: number | null, h: number | null) => (w && h ? `${Math.min(w, h)}p` : null)

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** The clip to recreate: a library file, a post's video or a chat's video. */
  video: AiVideoReferenceRef
  /** The clip's file, shown at the top. */
  previewUrl?: string | null
  /** Where the 1080p copy lands: this chat (a new video card), else the library (this folder). */
  sessionId?: string | null
  folderId?: string | null
  /** Started: the queued generation (the caller follows it). */
  onStarted: (generation: AiVideoGeneration) => void
}

/**
 * Recreate in 1080p: the same clip enlarged by one of the catalogue's upscalers, in its
 * order — each with its maker's mark, its badge, its price and usual time on this clip; one press starts it. The
 * original stays as it is.
 */
export function UpscaleVideoDialog({ open, onOpenChange, video, previewUrl, sessionId, folderId, onStarted }: Props) {
  const intl = useIntl()
  // Each upscaler's maker, badge and colour (the catalogue's card, by its key).
  const { catalogue } = useAiVideoGeneration(open)
  const cardOf = (key: string) => catalogue?.upscalers?.find((u) => u.key === key) ?? null
  const [options, setOptions] = useState<AiVideoUpscaleOptions | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [picked, setPicked] = useState<AiVideoUpscaler["key"] | null>(null)
  const [starting, setStarting] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  // The start whose answer was lost: what was asked, and the key it was sent with.
  const unanswered = useRef<{ ask: string; key: string } | null>(null)
  const { kind: videoKind, id: videoId } = video

  useEffect(() => {
    if (!open) return
    let live = true
    // eslint-disable-next-line react-hooks/set-state-in-effect -- each opening reads the prices afresh
    setOptions(null); setLoadError(null); setRefusal(null)
    getUpscaleOptions({ kind: videoKind, id: videoId }).then((read) => {
      if (!live) return
      setOptions(read)
      // The first one the clip fits, in the window's order (Standard first).
      setPicked(read.upscalers.find((u) => !u.refusal)?.key ?? null)
    }, (err) => {
      if (!live) return
      const code = err instanceof ApiError ? err.code : null
      setLoadError(code && AI_VIDEO_START_REFUSALS.has(code) ? aiVideoFailureText(code, intl) : apiErrorText(err, intl) || aiVideoFailureText("", intl))
    })
    return () => { live = false }
  }, [open, videoKind, videoId, intl])

  const choice = options?.upscalers.find((u) => u.key === picked) ?? null

  const start = async () => {
    if (!choice) return
    setStarting(true)
    setRefusal(null)
    try {
      // A start whose answer never came may be running and paid for: the same ask again carries the same key.
      const input = { video: { kind: videoKind, id: videoId }, upscaler: choice.key, sessionId, folderId }
      const ask = JSON.stringify(input)
      if (unanswered.current?.ask !== ask) unanswered.current = { ask, key: crypto.randomUUID() }
      const made = await startUpscale({ ...input, idempotencyKey: unanswered.current.key })
      unanswered.current = null
      if (made.status === "succeeded") notifyCreditsSpent()
      onStarted(made)
      onOpenChange(false)
    } catch (err) {
      if (startLeftNothing(err, AI_VIDEO_START_REFUSALS)) unanswered.current = null
      // Short of credits: the shared Buy credits dialog (apiRequest raised it).
      if (isLimitError(err)) return
      const code = err instanceof ApiError ? err.code : null
      const refused = code && AI_VIDEO_START_REFUSALS.has(code) ? code : null
      if (!refused) reportClientError("start video upscale", err)
      setRefusal(aiVideoFailureText(refused ?? "start_failed", intl, videoStartLimits(err)))
    } finally {
      setStarting(false)
    }
  }

  // Each one's badge: its card's own (the best quality), else the cheapest, the fastest (only among those that take the clip).
  const usable = options?.upscalers.filter((u) => !u.refusal) ?? []
  const cheapest = usable.length > 1 ? usable.reduce((a, b) => (b.price_credits < a.price_credits ? b : a)).key : null
  const fastest = usable.length > 1 ? usable.reduce((a, b) => (b.expected_seconds < a.expected_seconds ? b : a)).key : null
  const badge = (u: AiVideoUpscaler): string | null => {
    const own = cardOf(u.key)?.badge
    if (own === "best") return intl.formatMessage({ id: "ai_video.upscale.badge_best", defaultMessage: "Best quality" })
    if (own) return own
    if (u.key === cheapest) return intl.formatMessage({ id: "ai_video.upscale.badge_cheapest", defaultMessage: "Cheapest" })
    if (u.key === fastest) return intl.formatMessage({ id: "ai_video.upscale.badge_fastest", defaultMessage: "Fastest" })
    return null
  }

  const clip = options?.video
  const from = clip ? pLabel(clip.width, clip.height) : null
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="gap-5 sm:max-w-lg" data-testid="upscale-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <RiHdLine className="size-5 text-spot-text" aria-hidden />
            {intl.formatMessage({ id: "ai_video.upscale.title", defaultMessage: "Recreate in 1080p" })}
          </DialogTitle>
          <DialogDescription>
            {intl.formatMessage({ id: "ai_video.upscale.description", defaultMessage: "The same video, sharper and in 1080p. This one stays as it is." })}
          </DialogDescription>
        </DialogHeader>

        {/* The clip and what it becomes: 480p → 1080p. */}
        <div className="flex items-center gap-4 rounded-2xl border border-line bg-panel p-3" data-testid="upscale-clip">
          <div className="relative flex h-20 w-14 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-black/80 text-faint">
            {previewUrl ? (
              <video src={`${previewUrl}#t=0.1`} muted playsInline preload="metadata" aria-hidden className="size-full object-cover" />
            ) : <Film className="size-5" aria-hidden />}
          </div>
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <div className="flex items-center gap-2 text-lg font-semibold tabular-nums">
              <span className="text-dim">{from ?? "…"}</span>
              <ArrowRight className="size-4 text-faint" aria-hidden />
              <span className="rounded-md bg-accent px-1.5 py-0.5 text-sm text-accent-foreground">{UPSCALE_TARGET_LABEL}</span>
            </div>
            {clip?.width && clip.height ? (
              <span className="text-xs text-faint tabular-nums" data-testid="upscale-video-size">
                {intl.formatMessage({ id: "ai_video.upscale.from", defaultMessage: "{seconds} s · {w}×{h} → {ow}×{oh}" },
                  { seconds: Math.round(clip.seconds), w: clip.width, h: clip.height, ow: choice?.width ?? "…", oh: choice?.height ?? "…" })}
              </span>
            ) : null}
          </div>
        </div>

        {loadError ? (
          <p role="alert" className="text-sm text-danger" data-testid="upscale-load-error">{loadError}</p>
        ) : !options ? (
          <div className="flex justify-center py-8 text-faint"><Loader2 className="size-5 animate-spin" aria-hidden /></div>
        ) : (
          <div role="radiogroup" aria-label={intl.formatMessage({ id: "ai_video.upscale.pick", defaultMessage: "Upscaler" })} className="flex flex-col gap-2.5">
            {options.upscalers.map((u) => {
              const card = cardOf(u.key)
              const Icon = getVideoMakerIcon(card?.maker) ?? Film
              const on = u.key === picked
              const tag = u.refusal ? null : badge(u)
              const why = u.refusal === "upscale_too_long"
                ? intl.formatMessage({ id: "ai_video.upscale.too_long", defaultMessage: "Takes videos up to {n} s" }, { n: u.max_seconds })
                : u.refusal ? aiVideoFailureText(u.refusal, intl) : null
              return (
                <button
                  key={u.key}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  disabled={!!u.refusal || starting}
                  data-testid={`upscale-option-${u.key}`}
                  onClick={() => setPicked(u.key)}
                  className={cn(
                    "group relative flex w-full items-center gap-3.5 rounded-2xl border p-3.5 text-left transition-all",
                    on ? "border-spot-text bg-accent/[0.06] shadow-sm ring-1 ring-spot-text" : "border-line hover:border-line2 hover:bg-panel",
                    u.refusal && "cursor-not-allowed opacity-55 hover:border-line hover:bg-transparent",
                  )}
                >
                  <span className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-foreground/[0.07] text-dim">
                    <Icon className="size-5" />
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col gap-1">
                    <span className="flex flex-wrap items-center gap-1.5">
                      <span className="text-sm font-semibold">{u.label}</span>
                      {tag && (
                        <span className={cn("rounded-full px-2 py-px text-[11px] font-medium", (card && TONES[card.tone]) || NEUTRAL_TONE)} data-testid={`upscale-badge-${u.key}`}>{tag}</span>
                      )}
                    </span>
                    <span className="text-xs text-dim">{aiVideoToolSummary("upscaler", u, intl)}</span>
                    {!why && u.parts > 1 && (
                      <span className="text-xs text-ink" data-testid={`upscale-parts-${u.key}`}>
                        {intl.formatMessage(
                          { id: "ai_video.upscale.parts", defaultMessage: "Longer than {n} s: split into {parts} parts, then joined back into one video" },
                          { n: u.part_seconds, parts: u.parts },
                        )}
                      </span>
                    )}
                    {why ? (
                      <span className="text-xs text-faint">{why}</span>
                    ) : (
                      <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-dim">
                        <UpscalePriceTag credits={u.price_credits} />
                        <span className="inline-flex items-center gap-1"><Clock className="size-3.5 text-faint" aria-hidden />{upscaleTimeText(u.expected_seconds, intl)}</span>
                      </span>
                    )}
                  </span>
                  <span className={cn("flex size-5 shrink-0 items-center justify-center rounded-full border transition-colors", on ? "border-accent bg-accent text-accent-foreground" : "border-line2")}>
                    {on && <Check className="size-3" aria-hidden />}
                  </span>
                </button>
              )
            })}
          </div>
        )}
        {refusal && <p role="alert" className="text-sm text-danger" data-testid="upscale-refusal">{refusal}</p>}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
          </Button>
          <Button variant="accent" disabled={!choice || starting} onClick={() => void start()} data-testid="upscale-start">
            {starting ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <RiHdLine className="size-4" aria-hidden />}
            {upscaleStartLabel(choice ? choice.price_credits : null, intl)}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
