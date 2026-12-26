"use client"

import { createElement, useState } from "react"
import dynamic from "next/dynamic"
import { ChevronDown, X } from "lucide-react"
import { useIntl } from "react-intl"

import { TOOL_PILL } from "@/components/chat/composer/glass"
import { videoModeHint } from "@/components/chat/videoMode/videoModeHint"
import { aiVideoSubscriptionName, UPSCALE_TARGET_LABEL } from "@/components/media/aiVideoText"
import { RiVideoAiLine } from "@/components/ui/reactIconsSubset"
import { Hint } from "@/components/ui/tooltip"
import { useLocalAiProviders } from "@/hooks/useLocalAiProviders"
import { cn } from "@/lib/utils"
import { getVideoMakerIcon } from "@/utils/referenceIcons"

import type { ComposerVideoSettings } from "./useComposerVideoSettings"

// The window is big and opened rarely: loaded on the first click.
const AiVideoDialog = dynamic(() => import("@/components/media/AiVideoDialog").then((m) => m.AiVideoDialog), { ssr: false })

const preloadDialog = () => void import("@/components/media/AiVideoDialog")

interface ComposerVideoControlsProps {
  settings: ComposerVideoSettings
  /** The message has a photo: the price counts it. */
  hasPhotos: boolean
  /** The message's first attached video (its chat file id): the changers and upscalers are priced for it. */
  videoId?: string | null
  /** The ×: the model cleared (the host also makes its role photos plain); default, the settings alone. */
  onClear?: () => void
  disabled?: boolean
}

/**
 * The composer's Video pill, beside the image pill: what a
 * video the user asks for in the chat is made with — the model, length and resolution on it;
 * the shape and the most one costs in its hint. It opens the Generate video window in settings mode (Done keeps
 * what was picked). It never makes a video: the chat does, when a
 * message asks for one. No model picked: it reads "AI Video" and
 * opens the window with none; once one is picked, its × (in the chevron's place, always shown)
 * clears it.
 */
export function ComposerVideoControls({ settings, hasPhotos, videoId = null, onClear, disabled = false }: ComposerVideoControlsProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const [open, setOpen] = useState(false)
  const [mounted, setMounted] = useState(false)
  const { model, upscaler, changer, choice, value } = settings
  const picked = !!(value || upscaler || changer)
  const { nameOf } = useLocalAiProviders()
  // A held subscription pick whose provider is off: the pill says so; its window picks another.
  const heldName = settings.heldSubscription ? aiVideoSubscriptionName(settings.heldSubscription, nameOf) : null
  const held = heldName
    ? formatMessage({ id: "chat.video_mode.held", defaultMessage: "{name} video · unavailable" }, { name: heldName })
    : null
  // The pill is short (the row has every tool on one line): the model and length; the hint has the rest.
  const seconds = choice ? formatMessage({ id: "ai_video.seconds", defaultMessage: "{seconds} s" }, { seconds: choice.duration }) : null
  // As the image pill, minimal: the model, short, its length and resolution.
  const words = held ?? (changer
    ? changer.label
    : upscaler
    ? [upscaler.label, UPSCALE_TARGET_LABEL].join(" · ")
    : model && choice
    ? [model.short_label || model.label, seconds, choice.resolution].join(" · ")
    : formatMessage({ id: "chat.video_mode.pill", defaultMessage: "AI Video" }))
  const summary = model && choice
    ? [model.label, seconds, choice.aspect, choice.resolution].join(" · ")
    : ""
  const price = settings.priceFor(hasPhotos)
  // A retired pick set to its replacement: said first, until the window is opened.
  const retired = settings.retiredFrom && (model ?? upscaler ?? changer)
    ? formatMessage({ id: "chat.video_mode.retired", defaultMessage: "{old} is no longer offered: set to {model}. " },
      { old: settings.retiredFrom, model: (model ?? upscaler ?? changer)!.label })
    : ""
  const hint = retired + (held
    ? formatMessage({ id: "chat.video_mode.hint_held", defaultMessage: "Video settings: {held}. Pick another model." }, { held })
    : changer
    ? formatMessage(
        { id: "chat.video_mode.hint_change", defaultMessage: "Change a video with {model}: attach a video and say what to change" },
        { model: changer.label },
      )
    : upscaler
    ? formatMessage(
        { id: "chat.video_mode.hint_upscale", defaultMessage: "Upscale to {target} with {model}: attach a video and ask to upscale it" },
        { target: UPSCALE_TARGET_LABEL, model: upscaler.label },
      )
    : model
    ? videoModeHint(summary, price, intl)
      // A costly model never starts at once: the chat shows its prompt to check first.
      + (model.confirm_first
        ? formatMessage({ id: "chat.video_mode.hint_confirm", defaultMessage: " · you check the prompt before it starts" })
        : "")
    : formatMessage({ id: "chat.video_mode.title", defaultMessage: "Video settings" }))

  // The picked model's (or upscaler's) maker mark, as the text model's pill; none or held, the AI video mark.
  const maker = held ? null : changer?.maker ?? upscaler?.maker ?? (model && choice ? model.maker : null)
  const makerIcon = getVideoMakerIcon(maker)

  const clearLabel = formatMessage({ id: "chat.video_mode.clear", defaultMessage: "Clear the video model" })

  return (
    <>
      <span className="group/vpill relative inline-flex shrink-0">
      <Hint content={hint}>
        <button
          type="button"
          data-testid="chat-video-mode"
          aria-label={hint}
          disabled={disabled}
          // Its code starts loading as the pointer comes, so the click opens it at once.
          onPointerEnter={preloadDialog}
          onFocus={preloadDialog}
          onClick={() => {
            setMounted(true)
            setOpen(true)
          }}
          className={cn(TOOL_PILL, "max-w-80")}
        >
          {makerIcon
            ? createElement(makerIcon, { className: "size-4 shrink-0", "aria-hidden": true })
            : <RiVideoAiLine className="size-[18px] shrink-0" aria-hidden />}
          <span className="min-w-0 truncate" data-testid="chat-video-words">{words}</span>
          {picked
            ? <span className="size-3.5 shrink-0" aria-hidden />
            : <ChevronDown className="size-3.5 shrink-0 text-faint" aria-hidden />}
        </button>
      </Hint>
      {picked && (
        <Hint content={clearLabel}>
        <button
          type="button"
          onClick={onClear ?? settings.clear}
          disabled={disabled}
          aria-label={clearLabel}
          data-testid="chat-video-clear"
          className="tap-target absolute right-1 top-1/2 flex size-7 -translate-y-1/2 cursor-pointer items-center justify-center rounded-md text-faint outline-none transition-colors hover:bg-glass-hover hover:text-ink focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none"
        >
          <X className="size-3.5" aria-hidden />
        </button>
        </Hint>
      )}
      </span>
      {mounted && (
        <AiVideoDialog mode="settings" open={open} onOpenChange={setOpen} value={value} onChange={settings.save} onClear={onClear ?? settings.clear} hasPhotos={hasPhotos} tools={{ value: changer?.id ?? upscaler?.id ?? null, onChange: settings.saveTool, videoId, photos: hasPhotos ? 1 : 0 }} />
      )}
    </>
  )
}
