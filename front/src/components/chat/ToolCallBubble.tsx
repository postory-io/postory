"use client"

import { useContext } from "react"
import { IntlContext } from "react-intl"
import { ChevronRight } from "lucide-react"
import { cn } from "@/lib/utils"
import { RiImageAiLine } from "@/components/ui/reactIconsSubset"
import { aspectRatio, ImageDrawing, imageBoxWidth } from "./cards/ImageDrawing"
import { ToolConnectorLogo } from "@/components/toolConnectors/ToolConnectorLogo"
import { chipText, connectorLogoOfTool, drawingAspect, getToolInfo } from "./toolInfo"

/** Whether a tool call shows a chip: its list wrapper is skipped when not, or
 * the list's gap stacks an empty row per hidden chip. */
export function toolChipVisible(toolName: string, modelNames: Record<string, string>, isActive?: boolean): boolean {
  const { transient } = getToolInfo(toolName, modelNames)
  return !transient || !!isActive
}

export interface ToolCallBubbleProps {
  toolName: string
  modelNames: Record<string, string>
  isActive?: boolean
  failed?: boolean
  /** The chip opens to what its call brought in (`ToolSourceChip`): its label becomes the toggle. */
  onToggle?: () => void
  expanded?: boolean
  toggleLabel?: string
  /** A custom connector call's saved connection name ("Used DeepWiki"). */
  connectorName?: string
}

/** A `tool_call` step of the transcript: its running label, past tense or failure (`toolInfo`). */
export function ToolCallBubble({ toolName, modelNames, isActive, failed: isFailed, onToggle, expanded, toggleLabel, connectorName }: ToolCallBubbleProps) {
  const intl = useContext(IntlContext)
  // A chip that opens to what its call read shows once the turn moved on, a transient step's too.
  if (!onToggle && !toolChipVisible(toolName, modelNames, isActive)) return null
  const { label, done, failed, image } = getToolInfo(toolName, modelNames, connectorName)
  const finished = isFailed && failed ? failed : done

  // The image model is drawing: the dot field stands where the image will come (ChatGPT-like).
  const drawing = image && isActive
  const logo = connectorLogoOfTool(toolName)
  const text = (
    <span className={cn("text-[12.5px]", !isActive && isFailed ? "text-block-text" : "text-dim", isActive && "shimmer-text")} aria-live={isActive ? "polite" : undefined}>
      {chipText(!isActive && finished ? finished : label, intl)}
    </span>
  )
  return (
    <div className={cn("flex w-full justify-start", drawing && "flex-col gap-3")}>
      <div className="flex items-center gap-2 py-1">
        {image && (
          <RiImageAiLine aria-hidden className={cn("size-3 shrink-0", isActive ? "text-wait animate-pulse" : isFailed ? "text-block" : "text-run")} />
        )}
        {logo && <ToolConnectorLogo logo={logo} name={logo} size="xs" />}
        {onToggle ? (
          <button
            type="button"
            onClick={onToggle}
            aria-expanded={!!expanded}
            aria-label={toggleLabel}
            className="tap-target group flex cursor-pointer items-center gap-1 rounded-sm hover:[&>span]:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {text}
            <ChevronRight aria-hidden className={cn("size-3.5 shrink-0 text-faint transition-transform duration-200 group-hover:text-dim", expanded && "rotate-90")} />
          </button>
        ) : text}
      </div>
      {drawing && <ImageDrawing aspect={drawingAspect(toolName)} className="max-w-full" style={{ width: imageBoxWidth(aspectRatio(drawingAspect(toolName))) }} />}
    </div>
  )
}
