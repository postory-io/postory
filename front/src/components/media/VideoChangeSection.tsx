"use client"

import { createElement, useEffect, useState } from "react"
import { Brush, Film } from "lucide-react"
import { useIntl } from "react-intl"

import { SegmentGroup, SettingsSection } from "@/components/chat/composer/settings"
import { changeOptions, type AiVideoChangeOptions, type AiVideoChangerModel } from "@/services/aiVideos"
import { getVideoMakerIcon } from "@/utils/referenceIcons"
import { changerPriceText, ChangePricedFor } from "@/components/media/videoToolPrice"

import { aiVideoToolSummary } from "./aiVideoText"

/** The changers priced for the video attached to the message (and whether they take its photos); null while there
 * is none, or its read failed (the rates stand then). */
export function useAttachedChangeOptions(videoId: string | null, photos: number): AiVideoChangeOptions | null {
  const [read, setRead] = useState<{ key: string; options: AiVideoChangeOptions } | null>(null)
  const key = videoId ? `${videoId}:${photos}` : null
  useEffect(() => {
    if (!videoId || !key) return
    let live = true
    // A refusal (an unread frame size) or a failed read leaves the rates: the chat answers with the reason.
    changeOptions({ kind: "chat_video", id: videoId }, photos).then(
      (options) => { if (live) setRead({ key, options }) },
      () => undefined,
    )
    return () => { live = false }
  }, [videoId, photos, key])
  return read && read.key === key ? read.options : null
}

/** The changer a Change on a video of `seconds` picks: the one held if it takes the clip, else the first that does
 * (the cheap words-only one first), else the one that takes the longest. */
export function changerFor(changers: AiVideoChangerModel[], held: string | null, seconds: number | null): string | null {
  const fits = (c: AiVideoChangerModel) => seconds == null || seconds <= c.max_seconds + 0.5
  const own = changers.find((c) => c.id === held)
  if (own && fits(own)) return own.id
  return (changers.find(fits) ?? [...changers].sort((a, b) => b.max_seconds - a.max_seconds)[0])?.id ?? null
}

/**
 * The chat's Video settings, under the video models ("…"):
 * the changers. They make no new video — the one picked changes a video the user sends
 * or names in the chat, as their words say, its motion, camera and sound kept.
 */
export function VideoChangeSection({ changers, clip, value, onChange, onClear, clearTitle }: {
  changers: AiVideoChangerModel[]
  /** The attached video's own prices. */
  clip: AiVideoChangeOptions | null
  value: string | null
  onChange: (id: string) => void
  onClear?: () => void
  clearTitle?: string
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  return (
    <SettingsSection
      label={formatMessage({ id: "ai_video.changer.section", defaultMessage: "Change a video" })}
      className="mt-2 border-t border-line2 pt-4"
      data-testid="ai-video-changers"
    >
      <p className="text-xs text-dim">
        {formatMessage({
          id: "ai_video.changer.about",
          defaultMessage: "For a video you already have: swap, add or remove something in it. Its motion, camera and sound stay.",
        })}
      </p>
      <ChangePricedFor clip={clip} />
      <SegmentGroup
        variant="row"
        columns={1}
        value={value}
        onChange={onChange}
        onClear={onClear}
        clearTitle={clearTitle}
        options={changers.map((c) => ({
          value: c.id,
          label: c.label,
          icon: createElement(getVideoMakerIcon(c.maker) ?? Film, { "aria-hidden": true }),
          hint: [aiVideoToolSummary("changer", c, intl), formatMessage({ id: "ai_video.upscaler.max", defaultMessage: "up to {n} s" }, { n: c.max_seconds })].join(" · "),
          meta: changerPriceText(c, clip, intl),
        }))}
      />
    </SettingsSection>
  )
}

/** The window's right side while a changer is picked: what it keeps and what it makes, and how to use
 * it — the words are written in the chat. */
export function VideoChangeHowTo({ changer, clip, className }: {
  changer: AiVideoChangerModel
  clip: AiVideoChangeOptions | null
  className?: string
}) {
  const { formatMessage } = useIntl()
  return (
    <div className={className} data-testid="ai-video-change-howto">
      <div className="flex items-center gap-2">
        <Brush className="size-4 text-faint" aria-hidden />
        <p className="text-sm font-medium text-ink">{changer.label}</p>
      </div>
      <p className="text-sm text-dim" data-testid="ai-video-change-keeps">
        {changer.resolution
          ? formatMessage(
              { id: "ai_video.changer.makes_resolution", defaultMessage: "Makes a {resolution} video of the same shape and length, with the same motion, camera and sound. Only what you ask changes." },
              { resolution: changer.resolution },
            )
          : formatMessage({ id: "ai_video.changer.keeps_all", defaultMessage: "Keeps your video as it is: its size, shape, length, motion, camera and sound. Only what you ask changes." })}
        {" "}
        {changer.max_photos > 0
          ? formatMessage(
              { id: "ai_video.changer.limits_photos", defaultMessage: "Videos of {min}–{n} s; up to {photos} photos of a person or thing to put in." },
              { min: changer.min_seconds, n: changer.max_seconds, photos: changer.max_photos },
            )
          : formatMessage(
              { id: "ai_video.changer.limits_words", defaultMessage: "Videos up to {n} s; words only, no photos." },
              { n: changer.max_seconds },
            )}
      </p>
      <p className="text-sm text-ink">
        {clip
          ? formatMessage({ id: "ai_video.changer.howto_attached", defaultMessage: "Your video is attached. Say in the chat what to change: “make the flowers sunflowers”." })
          : formatMessage({ id: "ai_video.changer.howto", defaultMessage: "Attach a video in the chat, or press Change on one, and say what to change: “make the flowers sunflowers”." })}
      </p>
    </div>
  )
}
