"use client"

import { useId, type SVGProps } from "react"

import { cn } from "@/lib/utils"

/**
 * react-icons' RiChatAi4Line glyph (Remix Icon, Apache-2.0),
 * drawn here so its fill can be a gradient. Was RiAi, RiAiAgentLine, RiChatSmileAi3Line.
 */
const AI_GLYPH_PATH =
  "M14 4.99997H4V18.3848L5.7627 17H20V11H22V18C22 18.5523 21.5523 19 21 19H6.4541L2 22.5V3.99997C2.00002 3.4477 2.44773 2.99996 3 2.99996H14V4.99997ZM19.5293 1.3193C19.7058 0.893513 20.2942 0.8935 20.4707 1.3193L20.7236 1.93063C21.1555 2.97343 21.9615 3.80614 22.9746 4.2568L23.6914 4.57614C24.1022 4.75882 24.1022 5.35635 23.6914 5.53903L22.9326 5.87692C21.945 6.3162 21.1534 7.11943 20.7139 8.1279L20.4668 8.69333C20.2863 9.10747 19.7136 9.10747 19.5332 8.69333L19.2861 8.1279C18.8466 7.11942 18.0551 6.3162 17.0674 5.87692L16.3076 5.53903C15.8974 5.35618 15.8974 4.75895 16.3076 4.57614L17.0254 4.2568C18.0384 3.80614 18.8445 2.97343 19.2764 1.93063L19.5293 1.3193Z"

/** The brand lime into its deep text green, along the diagonal (design tokens, globals.css). */
const STOPS = [["0%", "var(--spot)"], ["100%", "var(--spot-text)"]] as const

/** The AI assistant's icon in the green gradient (green only). */
export function GradientAiIcon({ className, ...props }: SVGProps<SVGSVGElement>) {
  // One gradient per instance: two icons on a page must not share an id.
  const id = `ai-gradient-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`
  return (
    <svg
      viewBox="0 0 24 24"
      aria-hidden="true"
      focusable="false"
      data-slot="gradient-ai-icon"
      className={cn("size-4 shrink-0", className)}
      {...props}
    >
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="1" y2="1">
          {STOPS.map(([offset, color]) => (
            <stop key={offset} offset={offset} style={{ stopColor: color }} />
          ))}
        </linearGradient>
      </defs>
      {/* A line glyph: its 2-unit outlines already match B / I / U, so no extra
          stroke (the one RiAi needed, made this one heavier). */}
      <path d={AI_GLYPH_PATH} fill={`url(#${id})`} />
    </svg>
  )
}
