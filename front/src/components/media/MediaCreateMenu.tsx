"use client"

import { CalendarPlus, Plus } from "lucide-react"
import { useId } from "react"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { ElementsIcon } from "@/components/layout/app-nav"
import { MEDIA_RAIL_BUTTON } from "@/components/chat/cards/MediaResultFrame"
import { GradientAiIcon } from "@/components/ui/gradient-ai-icon"
import { MdOutlineEditCalendar } from "@/components/ui/reactIconsSubset"
import { Hint } from "@/components/ui/tooltip"
import { useAuth } from "@/hooks/useAuth"
import { cn } from "@/lib/utils"
import type { MediaAsset } from "@/services/mediaLibrary"

export type MediaCreateSurface = "tile" | "bar" | "preview"

/** What the Media page's Create does (`useMediaCreate`), handed to the library and its preview. */
export interface MediaCreateActions {
  canCreatePost: boolean
  isPreparingPost: boolean
  createPost: (assets: MediaAsset[], surface: MediaCreateSurface) => void
  createInStudio: (assets: MediaAsset[], surface: MediaCreateSurface) => void
}

interface Props {
  /** `tile`: the round Write-a-post icon on a file's rail; `bar`: "Create (N)" beside the selection's actions; `preview`: "Create" in the preview's actions. */
  variant: MediaCreateSurface
  /** How many files it creates with (the bar's label). */
  count: number
  /** The file's name, for the tile's label. */
  name?: string
  /** The manual composer needs an account and a verified email (Home's New post rule). */
  canCreatePost: boolean
  disabled?: boolean
  className?: string
  onCreatePost: () => void
  onCreateInStudio: () => void
  /** One file: "Add as element" under the post items (an audio as a voice); absent on the bar. */
  onAddAsElement?: () => void
}

/**
 * The Media page's Create: a lime "+" (Home's New post button; on a file's tile the rail's round Write-a-post icon) whose menu makes
 * a post with the file(s) in the composer, right here, or opens a new agent
 * chat on Home with them attached.
 */
export function MediaCreateMenu({ variant, count, name, canCreatePost, disabled = false, className, onCreatePost, onCreateInStudio, onAddAsElement }: Props) {
  const intl = useIntl()
  const label = intl.formatMessage({ id: "media_library.create", defaultMessage: "Create" })
  const { user } = useAuth()
  const hintId = useId()
  // Why Create post is off, under it (touch has no hover): the composer needs an account and a verified email.
  const createPostLabel = intl.formatMessage({ id: "media_library.create_post", defaultMessage: "Create post" })
  const blockedHint = canCreatePost || !user ? null
    : !user.has_connectors
      ? intl.formatMessage({ id: "media_library.create_post_needs_channel", defaultMessage: "Connect a channel to create a post" })
      : !user.is_email_verified
        ? intl.formatMessage({ id: "media_library.create_post_needs_email", defaultMessage: "Verify your email to create a post" })
        : null
  return (
    <DropdownMenu>
      {variant === "tile" ? (
        // The chat card's own Write a post look: a round glass icon on the rail, never a lime "+".
        <Hint content={createPostLabel} side="left">
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="ghost" size="icon" disabled={disabled} data-testid="media-tile-create"
              className={cn(MEDIA_RAIL_BUTTON, className)}
              aria-label={onAddAsElement
                ? intl.formatMessage({ id: "media_library.create_with_any", defaultMessage: "Create with {name}" }, { name })
                : intl.formatMessage({ id: "media_library.create_with", defaultMessage: "Create a post with {name}" }, { name })}>
              <MdOutlineEditCalendar className="size-4" aria-hidden />
            </Button>
          </DropdownMenuTrigger>
        </Hint>
      ) : (
        <DropdownMenuTrigger asChild>
          <Button type="button" variant="accent" disabled={disabled} className={className}
            data-testid={variant === "bar" ? "library-create-selected" : "media-preview-create"}>
            {/* The viewer's Create wears its tile's icon ("…"). */}
            {variant === "preview" ? <MdOutlineEditCalendar className="size-4" aria-hidden /> : <Plus className="size-4" aria-hidden />}
            {variant === "bar"
              ? intl.formatMessage({ id: "media_library.create_selected", defaultMessage: "Create ({count})" }, { count })
              : label}
          </Button>
        </DropdownMenuTrigger>
      )}
      <DropdownMenuContent collisionPadding={12} align={variant === "tile" ? "end" : "start"} className="min-w-52">
        <DropdownMenuItem data-testid="media-create-post" disabled={!canCreatePost} onSelect={onCreatePost}
          aria-label={blockedHint ? createPostLabel : undefined} aria-describedby={blockedHint ? hintId : undefined}
          className={cn(blockedHint && "items-start")}>
          <CalendarPlus aria-hidden className={cn(blockedHint && "mt-0.5")} />
          <span className="flex flex-col">
            {createPostLabel}
            {blockedHint && <span id={hintId} className="text-xs text-dim" data-testid="media-create-post-hint">{blockedHint}</span>}
          </span>
        </DropdownMenuItem>
        <DropdownMenuItem data-testid="media-create-studio" onSelect={onCreateInStudio}>
          <GradientAiIcon className="size-4" aria-hidden />
          {intl.formatMessage({ id: "media_library.create_in_studio", defaultMessage: "Create post in AI Studio" })}
        </DropdownMenuItem>
        {onAddAsElement && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem data-testid="media-create-element" onSelect={onAddAsElement}>
              <ElementsIcon className="size-4" aria-hidden />
              {intl.formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" })}
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
