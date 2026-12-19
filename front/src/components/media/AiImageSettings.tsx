"use client"

import { useEffect } from "react"
import { ImageIcon, Loader2 } from "lucide-react"
import { useIntl } from "react-intl"

import { RatioTiles, SegmentGroup, SettingsSection, type RatioOption, type SegmentOption } from "@/components/chat/composer/settings"
import { PanelModelColumns, SectionStatusNote, useApiModelHeading } from "@/components/chat/modelSections"
import type { AiImageModel, AiImageResolution } from "@/services/aiImages"
import { getImageModelIcon } from "@/utils/referenceIcons"

import { aiImageAspectLabel, aiImageModelHint, aiImageRowLabel } from "./aiImageText"
import { hasModelColumns, useImageModelSections } from "./imageModelSections"
import { imageModelPriceMeta } from "@/components/media/modelPriceMeta"

/** One "Where" choice: its value and its words. */
export interface AiImageWhereOption {
  value: string
  label: string
  /** A second line: a post's first words, or what Auto picks now. */
  hint?: string
}

interface AiImageSettingsProps {
  models: AiImageModel[] | null
  modelId: string | null
  onModel: (id: string) => void
  /** The shapes offered ("match" only when there is a photo to be like). */
  shapes: string[]
  shape: string
  onShape: (aspect: string) => void
  /** Where the image goes (a chat only). */
  where?: { options: AiImageWhereOption[]; value: string; onChange: (value: string) => void } | null
  /**
   * The output size: the model's tiers, the one it draws, and the tier picked (kept
   * across models: each model's price is the one it would draw for it). Absent: no row.
   */
  resolution?: { options: AiImageResolution[]; value: string | null; picked: string | null; onChange: (id: string) => void } | null
  /**
   * The Generate image window: photos are chosen or not, so each model shows the one price this image
   * would cost ("up to N credits"); absent (the composer), its range without and with photos.
   */
  withPhotos?: boolean
  /** The models' list, the rest, or both (the Generate image window lays the two side by side). */
  part?: "all" | "models" | "options"
  /** A line under the shapes (the window: what the photos are for). */
  shapeNote?: string
}

const RATIOS: Record<string, [number, number] | null> = { "1:1": [1, 1], "4:5": [4, 5], "9:16": [9, 16], "16:9": [16, 9], match: null }

/**
 * An image's settings and nothing else, as the sections of a composer
 * settings panel: each model with what it is good at and the most an
 * image costs without and with photos (at the resolution it would draw), the resolution tiers the model has
 * (each with its square's side), the shape as ratio tiles and, in a chat, where it goes. No prompt
 * and no photos: the composer holds the words and the photos. The composer's image
 * settings and an offer card's Options… show it inside a SettingsPanel.
 */
export function AiImageSettings({ models, modelId, onModel, shapes, shape, onShape, where, resolution, withPhotos, part = "all", shapeNote }: AiImageSettingsProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const shapeOptions: RatioOption[] = shapes.map((a) => ({ value: a, label: aiImageAspectLabel(a, intl), ratio: RATIOS[a] ?? null }))
  const groups = useImageModelSections(models)
  const { onOpen } = groups
  const apiHeading = useApiModelHeading()
  // The panel opens with these settings: the subscriptions' state is read again then, as the text menus do.
  useEffect(() => onOpen(), [onOpen])

  // A subscription's row (`inSection`) sits under its section's header: named without it, no line repeating it.
  const option = (m: AiImageModel, disabled = false, inSection = false): SegmentOption => {
    const MakerIcon = getImageModelIcon(m.id) ?? ImageIcon
    const hint = inSection ? null : aiImageModelHint(m.id, intl)
    return {
      value: m.id,
      label: inSection ? aiImageRowLabel(m, intl) : m.label,
      icon: <MakerIcon aria-hidden />,
      ...(hint ? { hint } : {}),
      ...(disabled ? { disabled } : {}),
      ...(inSection ? { metaFit: true } : {}),
      meta: imageModelPriceMeta(m, withPhotos, resolution?.picked, intl),
    }
  }

  const modelSection = (
    <SettingsSection
      label={groups.sections.length > 0 ? apiHeading : formatMessage({ id: "ai_image.model_label", defaultMessage: "Model" })}
      data-testid="ai-image-models"
    >
      {!models ? (
        <Loader2 className="size-4 animate-spin text-dim" aria-hidden />
      ) : (
        <SegmentGroup
          variant="row"
          columns={1}
          value={modelId}
          onChange={onModel}
          data-testid="ai-image-model"
          options={groups.models.map((m) => option(m))}
        />
      )}
      {models && modelId && !models.some((m) => m.id === modelId) && (
        <p className="text-xs text-dim">{formatMessage({ id: "ai_image.model_unavailable", defaultMessage: "This model is unavailable. Choose another model." })}</p>
      )}
    </SettingsSection>
  )

  // A local subscription's model: its own heading, off while it is not ready, and what to do.
  const subscriptionSections = groups.sections.map(({ section, model }) => (
    <SettingsSection key={section.key} label={section.title} data-testid={`ai-image-model-section-${section.key}`}>
      <SegmentGroup
        variant="row"
        columns={1}
        value={modelId}
        onChange={onModel}
        data-testid="ai-image-model"
        options={[option(model, !section.ready, true)]}
      />
      {groups.statesKnown && <SectionStatusNote section={section} />}
    </SettingsSection>
  ))

  return (
    <>
      {/* The panel's subscriptions stand in a column right of the API models, as in the text model menus;
          the Generate image window, already two columns, keeps them under. */}
      {part === "all" && hasModelColumns(models) ? (
        <PanelModelColumns models={modelSection} sections={subscriptionSections} split="@[40rem]:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]" />
      ) : part !== "options" && (
        <>
          {modelSection}
          {subscriptionSections}
        </>
      )}

      {part !== "models" && resolution && resolution.options.length > 0 && (
        <SettingsSection label={formatMessage({ id: "ai_image.resolution_label", defaultMessage: "Resolution" })}>
          <SegmentGroup
            value={resolution.value}
            onChange={resolution.onChange}
            data-testid="ai-image-resolution"
            options={resolution.options.map((r) => ({
              value: r.id,
              label: r.id,
              hint: formatMessage({ id: "ai_image.resolution_side", defaultMessage: "{side} px" }, { side: r.side }),
            }))}
          />
        </SettingsSection>
      )}

      {part !== "models" && (
      <SettingsSection label={formatMessage({ id: "ai_image.aspect_label", defaultMessage: "Shape" })}>
        <RatioTiles options={shapeOptions} value={shape} onChange={onShape} data-testid="ai-image-shape" />
        {shapeNote && <p className="text-xs text-faint" data-testid="ai-image-shape-note">{shapeNote}</p>}
      </SettingsSection>
      )}

      {part !== "models" && where && (
        <SettingsSection label={formatMessage({ id: "ai_image.where_label", defaultMessage: "Where" })}>
          <SegmentGroup
            // Past three places two a row: each post's words get room to be read.
            columns={where.options.length > 3 ? 2 : "auto"}
            value={where.value}
            onChange={where.onChange}
            options={where.options}
            data-testid="ai-image-where"
          />
        </SettingsSection>
      )}
    </>
  )
}
