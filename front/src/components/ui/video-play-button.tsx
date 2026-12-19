import type { ComponentProps } from "react"
import { Pause, Play } from "lucide-react"

import { cn } from "@/lib/utils"

export interface VideoPlayButtonProps extends ComponentProps<"button"> {
  playing?: boolean
  size?: "compact" | "default"
}

export function VideoPlayButton({
  playing = false,
  size = "default",
  type = "button",
  className,
  ...props
}: VideoPlayButtonProps) {
  const Icon = playing ? Pause : Play

  return (
    <button
      type={type}
      data-slot="video-play-button"
      className={cn(
        "inline-flex shrink-0 cursor-pointer items-center justify-center rounded-full bg-black/55 text-spot transition-colors hover:bg-black/70 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-white/80 disabled:pointer-events-none disabled:opacity-50",
        size === "compact" ? "size-11" : "size-14",
        className,
      )}
      {...props}
    >
      <Icon
        aria-hidden="true"
        className={cn(
          "pointer-events-none shrink-0",
          size === "compact" ? "size-5" : "size-7",
          !playing && "ml-0.5 fill-current",
        )}
      />
    </button>
  )
}
