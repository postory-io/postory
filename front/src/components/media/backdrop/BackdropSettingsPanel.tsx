"use client"

import { useId } from "react"
import { useIntl } from "react-intl"

import { RatioTiles, SegmentGroup, SettingsSection, type RatioOption } from "@/components/chat/composer/settings"
import {
  BACKDROP_SHADOWS, BACKDROP_SHAPES, CORNERS_MAX, PADDING_MAX,
  type BackdropSettings, type BackdropShadow, type BackdropShape,
} from "@/lib/backdropGeometry"

import { TOUCH_SEGMENTS } from "./backdropChoice"

/** Shape, margins, corners and shadow. */
export function BackdropSettingsPanel({ settings, onChange, backgroundSize, disabled }: {
  settings: BackdropSettings
  onChange: (change: Partial<BackdropSettings>) => void
  /** Draws the "Background" shape as the chosen background's own. */
  backgroundSize: [number, number] | null
  disabled: boolean
}) {
  const { formatMessage } = useIntl()
  const shapes = BACKDROP_SHAPES.map<RatioOption>((shape) => {
    if (shape === "auto") {
      return {
        value: shape, ratio: null,
        label: formatMessage({ id: "backdrop.shape.auto", defaultMessage: "Auto" }),
        name: formatMessage({ id: "backdrop.shape.auto_name", defaultMessage: "Auto, even margins on every side" }),
      }
    }
    if (shape === "background") {
      return { value: shape, ratio: backgroundSize ?? [3, 2], label: formatMessage({ id: "backdrop.shape.background", defaultMessage: "Background" }) }
    }
    const [across, down] = shape.split(":").map(Number)
    return { value: shape, ratio: [across, down], label: shape }
  })
  const shadowLabels: Record<BackdropShadow, string> = {
    none: formatMessage({ id: "backdrop.shadow.none", defaultMessage: "None" }),
    soft: formatMessage({ id: "backdrop.shadow.soft", defaultMessage: "Soft" }),
    strong: formatMessage({ id: "backdrop.shadow.strong", defaultMessage: "Strong" }),
  }
  return (
    <div className="grid shrink-0 grid-cols-2 gap-x-5 gap-y-4" data-testid="backdrop-settings">
      <SettingsSection label={formatMessage({ id: "backdrop.shape", defaultMessage: "Shape" })}>
        {/* One row: the two words take the room they need, the ratios share the rest. */}
        <RatioTiles options={shapes} value={settings.shape} disabled={disabled} columns={6}
          className="grid-cols-3 min-[480px]:grid-cols-[repeat(6,auto)]"
          onChange={(shape) => onChange({ shape: shape as BackdropShape })} data-testid="backdrop-shape" />
      </SettingsSection>
      <PercentSlider label={formatMessage({ id: "backdrop.margins", defaultMessage: "Margins" })} value={settings.padding} max={PADDING_MAX}
        disabled={disabled} onChange={(padding) => onChange({ padding })} data-testid="backdrop-margins" />
      <PercentSlider label={formatMessage({ id: "backdrop.corners", defaultMessage: "Corners" })} value={settings.corners} max={CORNERS_MAX}
        disabled={disabled} onChange={(corners) => onChange({ corners })} data-testid="backdrop-corners" />
      <SettingsSection label={formatMessage({ id: "backdrop.shadow", defaultMessage: "Shadow" })}>
        <SegmentGroup options={BACKDROP_SHADOWS.map((value) => ({ value, label: shadowLabels[value] }))} value={settings.shadow}
          disabled={disabled} onChange={(shadow) => onChange({ shadow: shadow as BackdropShadow })} className={TOUCH_SEGMENTS} data-testid="backdrop-shadow" />
      </SettingsSection>
    </div>
  )
}

/** A percent on the browser's own range input (arrows, Home and End, a mirrored page), its value beside its name. */
function PercentSlider({ label, value, max, onChange, disabled, "data-testid": testId }: {
  label: string
  value: number
  max: number
  onChange: (value: number) => void
  disabled: boolean
  "data-testid": string
}) {
  const intl = useIntl()
  const id = useId()
  const text = intl.formatNumber(value / 100, { style: "percent" })
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <div className="flex items-baseline justify-between gap-2 text-[13px] leading-[18px]">
        <label htmlFor={id} className="min-w-0 truncate font-display font-normal text-faint">{label}</label>
        <span aria-hidden className="shrink-0 tabular-nums text-ink">{text}</span>
      </div>
      <input id={id} type="range" min={0} max={max} step={1} value={value} disabled={disabled} aria-valuetext={text}
        onChange={(event) => onChange(Number(event.currentTarget.value))} data-testid={testId}
        className="block h-6 w-full cursor-pointer rounded-md accent-spot-text outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50 max-md:h-11" />
    </div>
  )
}
