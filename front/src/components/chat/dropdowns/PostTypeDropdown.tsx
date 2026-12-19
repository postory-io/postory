"use client"

import { useIntl } from "react-intl"
import { ChevronDown, X } from "lucide-react"
import { TfiLayoutListThumb } from "@/components/ui/reactIconsSubset"
import { Button } from "@/components/ui/button"
import {
  ResponsiveDropdown,
  ResponsiveDropdownClearButton,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
  ResponsiveDropdownTrigger,
} from "@/components/ui/responsive-dropdown"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import type { ReferenceItem, DropdownOption } from "@/types/reference"
import { postTypeDescription, postTypeName } from "@/utils/postTypeLabel"

interface PostTypeDropdownProps {
  postTypes: ReferenceItem[]
  selectedPostType: DropdownOption | null
  onSelectPostType: (postType: DropdownOption) => void
  /** Called when the user clears the selection */
  onClear?: () => void
  /** Show only icon, no text or chevron */
  compact?: boolean
  /** When true, the type is fixed and can't be changed (e.g. thread chats) */
  disabled?: boolean
  /** Tooltip text shown on hover when disabled */
  disabledReason?: string
}

export function PostTypeDropdown({ postTypes, selectedPostType, onSelectPostType, onClear, compact = false, disabled = false, disabledReason }: PostTypeDropdownProps) {
  const intl = useIntl()
  const postTypeText = intl.formatMessage({ id: "chat.toolbar.post_type", defaultMessage: "Post format" })
  const selectedName = selectedPostType ? postTypeName(intl, selectedPostType.slug, selectedPostType.name) : null
  if (disabled) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            type="button"
            variant={selectedPostType ? "default" : "outline"}
            size="sm"
            aria-disabled
            className={cn("gap-2 min-w-0 cursor-not-allowed opacity-60")}
            onClick={(e) => e.preventDefault()}
          >
            <TfiLayoutListThumb className="size-4 shrink-0" />
            {!compact && <span className="truncate">{selectedName ?? postTypeText}</span>}
          </Button>
        </TooltipTrigger>
        {disabledReason && <TooltipContent side="top">{disabledReason}</TooltipContent>}
      </Tooltip>
    )
  }

  return (
    <ResponsiveDropdown>
      <ResponsiveDropdownTrigger asChild>
        <Button variant={selectedPostType ? "default" : "outline"} size="sm" className="gap-2 min-w-0" aria-label={compact ? selectedName ?? postTypeText : undefined}>
          <TfiLayoutListThumb className="size-4 shrink-0" />
          {!compact && <span className="truncate">{selectedName ?? postTypeText}</span>}
          {onClear && selectedPostType ? (
            <ResponsiveDropdownClearButton onClear={onClear}><X className="size-3 hover:text-foreground" /></ResponsiveDropdownClearButton>
          ) : !compact ? (
            <ChevronDown className="size-3" />
          ) : null}
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent title={intl.formatMessage({ id: "chat.toolbar.select_post_type", defaultMessage: "Select post format" })} align="start" side="bottom" className="w-[400px]" onClear={onClear && selectedPostType ? onClear : undefined}>
        {postTypes.map((postType) => (
          <ResponsiveDropdownItem
            key={postType.id}
            onClick={() => {
              if (selectedPostType?.slug === postType.slug && onClear) {
                onClear()
              } else {
                onSelectPostType({ slug: postType.slug, name: postType.name })
              }
            }}
            selected={selectedPostType?.slug === postType.slug}
            className="flex-col items-start"
          >
            <span>{postTypeName(intl, postType.slug, postType.name)}</span>
            {postType.description && (
              <span className="text-xs text-muted-foreground">
                {postTypeDescription(intl, postType.slug, postType.description)}
              </span>
            )}
          </ResponsiveDropdownItem>
        ))}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}
