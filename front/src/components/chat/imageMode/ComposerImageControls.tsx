"use client"

import { createElement, useState } from "react"
import { ChevronDown } from "lucide-react"
import { useIntl } from "react-intl"

import { TOOL_PILL } from "@/components/chat/composer/glass"
import { PANEL_WIDE_WIDTH } from "@/components/chat/modelSections"
import { SettingsPanel } from "@/components/chat/composer/settings"
import { AiImageSettings } from "@/components/media/AiImageSettings"
import { aiImageRowLabel } from "@/components/media/aiImageText"
import { hasModelColumns } from "@/components/media/imageModelSections"
import { DEFAULT_ASPECT } from "@/components/media/useAiImageForm"
import { RiImageAiLine } from "@/components/ui/reactIconsSubset"
import { useRoomySide } from "@/hooks/useRoomySide"
import { MATCH_ASPECT } from "@/services/aiImages"
import { cn } from "@/lib/utils"
import { getImageModelIcon } from "@/utils/referenceIcons"

import { whereOptions, whereShort, whereTarget, whereValue } from "./imageWhere"
import type { ComposerImageSettings } from "./useComposerImageSettings"

interface ComposerImageControlsProps {
  imageSettings: ComposerImageSettings
  /** The composer has a photo: "Like the photo" is a shape. */
  hasPhotos: boolean
  disabled?: boolean
}

/** A model's name on the pill, the one long one shortened. */
const pillModel = (label: string) => label.replace(/^Grok Imagine Image\b/i, "Grok Imagine")

/**
 * The composer's image pill: the model an image would be drawn with and,
 * where they are not the defaults, its resolution, shape and place. It opens the image settings
 * in the composer's settings panel. It never draws: an image comes when a message asks
 * for one, with these settings.
 */
export function ComposerImageControls({ imageSettings, hasPhotos, disabled = false }: ComposerImageControlsProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const [open, setOpen] = useState(false)
  const { ref: triggerRef, side: panelSide, measure: measureSide } = useRoomySide()
  const title = formatMessage({ id: "chat.image_mode.settings_title", defaultMessage: "Image settings" })
  const shape = imageSettings.shapeFor(hasPhotos)
  const shapes = hasPhotos ? [MATCH_ASPECT, ...imageSettings.aspects] : imageSettings.aspects
  const posts = imageSettings.posts
  const { model, resolution, target, changed } = imageSettings
  // What differs from the defaults, after the model: the resolution, the shape, the place.
  const extras = model ? [
    resolution && resolution !== model.default_resolution ? resolution : null,
    shape !== MATCH_ASPECT && shape !== DEFAULT_ASPECT ? shape : null,
    target && posts ? whereShort(target, posts, intl) : null,
  ].filter((part): part is string => part !== null) : []
  const modelWord = model ? pillModel(aiImageRowLabel(model, intl)) : formatMessage({ id: "chat.image_mode.pill", defaultMessage: "Image" })
  const label = model
    ? formatMessage({ id: "chat.image_mode.settings_label", defaultMessage: "Image settings: {summary}" }, { summary: [model.label, ...extras].join(" · ") })
    : title

  const onOpenChange = (next: boolean) => {
    if (next) measureSide()
    setOpen(next)
    if (next) imageSettings.opened(hasPhotos)
  }

  return (
    <SettingsPanel
      title={title}
      className={cn(hasModelColumns(imageSettings.models?.models) ? PANEL_WIDE_WIDTH : "w-[min(calc(100vw-16px),440px)]", "gap-y-4")}
      tooltip={label}
      open={open}
      onOpenChange={onOpenChange}
      disabled={disabled}
      align="start"
      side={panelSide}
      data-testid="chat-image-popover"
      trigger={
        <button
          ref={triggerRef}
          type="button"
          data-testid="chat-image-mode"
          aria-label={label}
          data-changed={changed ? "" : undefined}
          disabled={disabled}
          className={cn(TOOL_PILL, "max-w-72")}
        >
          {/* The picked model's maker mark, as the text model's pill; none picked, the AI image mark. */}
          {model && getImageModelIcon(model.id)
            ? createElement(getImageModelIcon(model.id)!, { className: "size-4 shrink-0", "aria-hidden": true })
            : <RiImageAiLine className="size-[18px] shrink-0" aria-hidden />}
          <span className="min-w-0 truncate" data-testid="chat-image-words">
            {[modelWord, ...extras].join(" · ")}
          </span>
          <ChevronDown className="size-3.5 shrink-0 text-faint" aria-hidden />
        </button>
      }
    >
      <AiImageSettings
        models={imageSettings.models?.models ?? null}
        modelId={imageSettings.modelId}
        onModel={imageSettings.setModel}
        shapes={shapes}
        shape={shape}
        onShape={imageSettings.setAspect}
        resolution={{
          options: imageSettings.resolutions,
          value: imageSettings.resolution,
          picked: imageSettings.pickedResolution,
          onChange: imageSettings.setResolution,
        }}
        where={posts ? {
          options: whereOptions(posts, imageSettings.selectedPostIds, intl, true),
          value: whereValue(imageSettings.target),
          onChange: (value) => imageSettings.setTarget(whereTarget(value)),
        } : null}
      />
    </SettingsPanel>
  )
}
