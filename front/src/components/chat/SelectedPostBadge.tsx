"use client"

import { cn } from "@/lib/utils"
import { X } from "lucide-react"
import { FormattedMessage, useIntl } from "react-intl"

interface SelectedPostBadgeProps {
  /** 1-based board numbers of the ticked posts, or the one selected post's. */
  postIndex: number | readonly number[]
  onDeselect: () => void
  /** A turn runs: the server refuses a selection change then, so the × is shut (as the cards' ticks). */
  disabled?: boolean
  className?: string
}

/**
 * Badge component showing the currently selected posts.
 * Displays "Post X" (or "Posts 1, 3") with a close button that clears the selection.
 */
export function SelectedPostBadge({
  postIndex,
  onDeselect,
  disabled = false,
  className,
}: SelectedPostBadgeProps) {
  const { formatMessage, formatList } = useIntl()
  const numbers = typeof postIndex === "number" ? [postIndex] : postIndex
  return (
    <div
      className={cn(
        "inline-flex items-center gap-1.5 rounded-lg border border-spot-text bg-[color-mix(in_srgb,var(--spot)_6%,var(--background))] px-2 py-1 text-[11px]",
        className
      )}
    >
      <span className="text-spot-text">
        {numbers.length > 1
          ? <FormattedMessage id="chat.selected_posts.label" defaultMessage="Posts {list}" values={{ list: formatList(numbers.map(String), { type: "unit", style: "short" }) }} />
          : <FormattedMessage id="chat.selected_post.label" defaultMessage="Post {index}" values={{ index: numbers[0] }} />}
      </span>
      <button
        type="button"
        onClick={onDeselect}
        disabled={disabled}
        className="tap-target p-0.5 hover:bg-spot/15 transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
        aria-label={numbers.length > 1
          ? formatMessage({ id: "chat.selected_posts.clear", defaultMessage: "Clear selection" })
          : formatMessage({ id: "chat.selected_post.deselect", defaultMessage: "Deselect post" })}
      >
        <X className="size-3.5 text-muted-foreground" />
      </button>
    </div>
  )
}
