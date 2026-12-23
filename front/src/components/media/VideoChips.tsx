"use client"

import { usePlanGate } from "@/components/billing/plans/usePlanGate"
import { createElement, useEffect } from "react"
import { Clapperboard, Loader2, Volume2, VolumeX, X } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

import { TOOL_PILL } from "@/components/chat/composer/glass"
import { RatioTiles, SegmentGroup, SettingsSection, type RatioOption, type SegmentOption } from "@/components/chat/composer/settings"
import { SectionStatusNote, useApiModelHeading } from "@/components/chat/modelSections"
import { Hint } from "@/components/ui/tooltip"
import { useLocalAiProviders } from "@/hooks/useLocalAiProviders"
import { subscriptionProviderOf } from "@/lib/localAi"
import { cn } from "@/lib/utils"
import type { AiVideoModel } from "@/services/aiVideos"
import { getImageModelIcon, getVideoMakerIcon } from "@/utils/referenceIcons"

import { aiVideoAspectLabel, aiVideoToolSummary } from "./aiVideoText"
import { useImageModelSections } from "./imageModelSections"
import { VideoModelFeatures } from "./VideoModelFeatures"
import { aiVideoPrice, type AiVideoChoice } from "./useAiVideoForm"
import { videoModelPriceMeta } from "@/components/media/modelPriceMeta"

/** Every shape a video model may make; the model's own are the enabled ones. */
export const VIDEO_ASPECTS = ["9:16", "1:1", "16:9"]
const RATIOS: Record<string, [number, number]> = { "9:16": [9, 16], "1:1": [1, 1], "16:9": [16, 9] }

/** A model's lengths as the window offers them. */
export const videoLengths = (model: AiVideoModel) => (model.ui_durations.length ? model.ui_durations : model.durations)

/**
 * The picked settings as `model` would make them: the nearest length it takes, the picked
 * resolution and shape where it has them, else its own (a list row's price).
 */
export function choiceFor(model: AiVideoModel, choice: AiVideoChoice): AiVideoChoice {
  const lengths = videoLengths(model)
  const duration = lengths.includes(choice.duration) || !lengths.length
    ? choice.duration
    : lengths.reduce((best, s) => (Math.abs(s - choice.duration) < Math.abs(best - choice.duration) ? s : best), lengths[0])
  return {
    duration,
    resolution: model.resolutions.includes(choice.resolution) ? choice.resolution : model.defaults.resolution,
    aspect: model.aspects.includes(choice.aspect) ? choice.aspect : model.defaults.aspect,
    sound: model.sound === "always" ? true : choice.sound,
  }
}

/** A model's maker mark (its card's `maker`), the clapperboard for one this app has not heard of. */
export function VideoModelMark({ model, className }: { model: AiVideoModel; className?: string }) {
  return createElement(getVideoMakerIcon(model.maker) ?? Clapperboard, { className, "aria-hidden": true })
}

/** The clip's frame in pixels at a resolution and shape, as the catalogue knows it (its card's `sizes`); none
 * where it doesn't: a size is never guessed from the resolution's name. */
export function videoFramePixels(model: AiVideoModel, resolution: string, aspect: string): number[] | null {
  const px = model.sizes?.[resolution]?.[aspect]
  return px?.length === 2 ? px : null
}

/** What a model makes, in a few words: "480p–720p · 4–30 s". */
function modelSpecs(model: AiVideoModel, intl: IntlShape): string {
  const res = model.resolutions.length > 1 ? `${model.resolutions[0]}–${model.resolutions.at(-1)}` : model.resolutions[0] ?? ""
  const lengths = videoLengths(model)
  const secs = intl.formatMessage(
    { id: "ai_video.model_lengths", defaultMessage: "{least}–{most} s" },
    { least: Math.min(...lengths), most: Math.max(...lengths) },
  )
  // Each part stays whole on its line: a wrap breaks only between parts, never "4–30 / s".
  // (a no-break space for the space, a word joiner after the dash, where browsers also break).
  return [res, secs].filter(Boolean).map((part) => part.replaceAll(" ", " ").replaceAll("–", "–⁠")).join(" · ")
}

/**
 * A video's settings in one panel ("make all this ONE popup, the same as we did
 * for images"), as the composer's image settings: the models (mark, what it makes, the least a
 * clip costs, a check), then the length, resolution, shape, and sound where the model lets the
 * user choose. Both modes of the Generate video window lay it out at their top (models | options).
 */
export function VideoSettingsSections({ models, model, choice, onModel, onClearModel, onChoice, part = "all", heldId = null, compact = false, priceOn }: {
  models: AiVideoModel[] | null
  model: AiVideoModel | null
  choice: AiVideoChoice | null
  onModel: (id: string) => void
  /** A click on the chosen model (its check a × on hover) leaves none picked (the chat's Video pill). */
  onClearModel?: () => void
  onChoice: <K extends keyof AiVideoChoice>(key: K, value: AiVideoChoice[K]) => void
  /** The models' list, the chosen model's options, or both (the chat window lays the two side by side). */
  part?: "all" | "models" | "options"
  /** A held subscription choice the list no longer has (its provider off): shown in its section, unavailable. */
  heldId?: string | null
  /** What this video costs with a model (`useAiVideoForm`'s: its references and photo counted); none: the clip alone. */
  priceOn?: (model: AiVideoModel, at: AiVideoChoice) => number | null
  /** Only the picked model's row carries its summary and features: a short list (the Create video window). */
  compact?: boolean
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  const { nameOf } = useLocalAiProviders()
  const { openUpgrade } = usePlanGate()
  // A local subscription's model is its own section under the API models; none in production.
  const groups = useImageModelSections(models)
  const { onOpen } = groups
  const apiHeading = useApiModelHeading()
  const listsModels = part !== "options"
  // The panel opens with the models: the subscriptions' state is read again then, as the image menus do.
  useEffect(() => { if (listsModels) onOpen() }, [listsModels, onOpen])
  const heldProvider = subscriptionProviderOf(heldId)
  const heldSection = heldProvider ? groups.providerSection(heldProvider) : null
  const clearTitle = formatMessage({ id: "ai_video.model_clear", defaultMessage: "Click to pick no model" })
  const secs = (s: number) => formatMessage({ id: "ai_video.seconds", defaultMessage: "{seconds} s" }, { seconds: s })
  /** A model's row: what this video would cost with it at the picked settings ("from 45" beside a 375
   * button read wrong), its least only before a pick; a subscription's (0) reads "Free", as the image rows. */
  const option = (m: AiVideoModel, disabled = false): SegmentOption => {
    const at = choice ? choiceFor(m, choice) : null
    return {
      value: m.id,
      label: m.label,
      icon: <VideoModelMark model={m} />,
      // When to pick it first (the models read alike), then what it makes; compact: the picked one's only.
      ...(!compact || m.id === model?.id ? {
        hint: [aiVideoToolSummary("model", { key: m.chat_key, summary: m.summary }, intl), modelSpecs(m, intl)].filter(Boolean).join(" · "),
        footer: (tabbable: boolean) => <VideoModelFeatures model={m} tabbable={tabbable} />,
      } : {}),
      ...(disabled ? { disabled } : {}),
      ...videoModelPriceMeta(m, at, choice, at ? (priceOn ? priceOn(m, at) : aiVideoPrice(m, at, false)) : null, intl),
    }
  }
  // The window's lengths, plus the one this chat holds when the model takes it and the menu lacks it (an example's
  // 12 s on a model offering 5/10/15: it shows picked, not an unlit row ).
  const offered = model ? videoLengths(model) : []
  const lengths = model && choice && !offered.includes(choice.duration) && model.durations.includes(choice.duration)
    ? [...offered, choice.duration].sort((a, b) => a - b)
    : offered
  const missing = model ? VIDEO_ASPECTS.filter((a) => !model.aspects.includes(a)) : []
  const shapes: RatioOption[] = VIDEO_ASPECTS.map((a) => ({
    value: a,
    label: aiVideoAspectLabel(a, intl),
    ratio: RATIOS[a],
    disabled: !model?.aspects.includes(a),
  }))

  return (
    <>
      {part !== "options" && (
      <SettingsSection
        label={groups.sections.length > 0 || heldProvider ? apiHeading : formatMessage({ id: "ai_video.model_label", defaultMessage: "Model" })}
        data-testid="ai-video-models"
      >
        {!models ? (
          <Loader2 className="size-4 animate-spin text-dim" aria-hidden />
        ) : (
          <SegmentGroup
            variant="row"
            columns={1}
            value={model?.id ?? null}
            onChange={onModel}
            onClear={onClearModel}
            clearTitle={clearTitle}
            options={groups.models.map((m) => option(m))}
          />
        )}
      </SettingsSection>
      )}

      {/* Each subscription's model: its heading, off while it is not ready, and what to do (the image menus' look). */}
      {listsModels && groups.sections.map(({ section, model: m }) => (
        <SettingsSection key={m.id} label={section.title} data-testid={`ai-video-model-section-${section.key}`}>
          <SegmentGroup variant="row" columns={1} value={model?.id ?? null} onChange={onModel} onClear={onClearModel}
            clearTitle={clearTitle} options={[option(m, !section.ready)]} />
          {groups.statesKnown && <SectionStatusNote section={section} />}
        </SettingsSection>
      ))}

      {/* A held choice whose provider is off: it stays the choice, shown unavailable, until another is picked. */}
      {listsModels && models && heldId && heldProvider && (
        <SettingsSection
          label={heldSection?.title ?? formatMessage({ id: "ai_video.subscription_section", defaultMessage: "{name} subscription" }, { name: nameOf(heldProvider) })}
          data-testid={`ai-video-model-section-${heldProvider}`}
        >
          <SegmentGroup
            variant="row"
            columns={1}
            value={heldId}
            onChange={onModel}
            options={[{
              value: heldId,
              label: formatMessage({ id: "ai_video.subscription_model", defaultMessage: "{name} video" }, { name: nameOf(heldProvider) }),
              icon: createElement(getImageModelIcon(heldId) ?? Clapperboard, { "aria-hidden": true }),
              disabled: true,
            }]}
          />
          {!groups.statesKnown ? null : heldSection && !heldSection.ready ? (
            <SectionStatusNote section={heldSection} />
          ) : (
            <p className="px-2 text-[12.5px] leading-[17px] text-wait-text" data-testid="ai-video-model-held">
              {formatMessage(
                { id: "ai_video.subscription_off", defaultMessage: "Unavailable: {name} is off in Settings. Choose another model." },
                { name: nameOf(heldProvider) },
              )}
            </p>
          )}
        </SettingsSection>
      )}

      {part !== "models" && model && choice && (
        <>
          <SettingsSection label={formatMessage({ id: "ai_video.duration_label", defaultMessage: "Length" })} data-testid="ai-video-length">
            <SegmentGroup
              value={String(choice.duration)}
              onChange={(v) => onChoice("duration", Number(v))}
              columns={lengths.length > 6 ? 6 : "auto"}
              options={lengths.map((s) => ({ value: String(s), label: secs(s) }))}
            />
          </SettingsSection>

          <SettingsSection half label={formatMessage({ id: "ai_video.resolution_label", defaultMessage: "Resolution" })} data-testid="ai-video-quality">
            <SegmentGroup
              value={choice.resolution}
              onChange={(v) => {
                if (v === "1080p" && openUpgrade("video_resolution")) return
                onChoice("resolution", v)
              }}
              options={model.resolutions.map((r) => {
                const px = videoFramePixels(model, r, choice.aspect)
                return {
                  value: r,
                  label: r,
                  ...(px ? { hint: formatMessage({ id: "ai_video.resolution_pixels", defaultMessage: "{width} × {height}" }, { width: px[0], height: px[1] }) } : {}),
                }
              })}
            />
          </SettingsSection>

          {model.sound === "optional" && (
            <SettingsSection half label={formatMessage({ id: "ai_video.sound_label", defaultMessage: "Sound" })} data-testid="ai-video-sound">
              <SegmentGroup
                value={choice.sound ? "on" : "off"}
                onChange={(v) => onChoice("sound", v === "on")}
                options={[
                  { value: "on", label: formatMessage({ id: "ai_video.sound_on", defaultMessage: "On" }), icon: <Volume2 aria-hidden /> },
                  { value: "off", label: formatMessage({ id: "ai_video.sound_off", defaultMessage: "Off" }), icon: <VolumeX aria-hidden /> },
                ]}
              />
            </SettingsSection>
          )}

          <SettingsSection label={formatMessage({ id: "ai_video.aspect_label", defaultMessage: "Shape" })} data-testid="ai-video-shape">
            <RatioTiles options={shapes} value={choice.aspect} onChange={(v) => onChoice("aspect", v)} />
            {missing.length > 0 && (
              <p className="text-xs text-faint" data-testid="ai-video-shape-hint">
                {formatMessage(
                  { id: "ai_video.aspect_missing", defaultMessage: "{model} doesn't make {shapes} videos." },
                  { model: model.label, shapes: missing.join(", ") },
                )}
              </p>
            )}
          </SettingsSection>
        </>
      )}
    </>
  )
}
