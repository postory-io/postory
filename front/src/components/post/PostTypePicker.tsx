"use client"

import { useIntl } from "react-intl"
import { SegmentGroup } from "@/components/chat/composer/settings/SegmentGroup"
import { postTypeLabel } from "@/components/post/postTypeIssues"
import { postTypeFor, postTypes } from "@/lib/networkLimits"
import type { MediaKind } from "@/types/post"

interface PostTypePickerProps {
  platform: string
  /** The account's `post_type` setting; unset: what `itemCount` makes it (`autoPostType`). */
  value: unknown
  /** Part 1's attachments: what an unset type follows (Instagram's 2+ a carousel). */
  itemCount?: number
  mediaKind?: MediaKind
  onChange: (id: string) => void
  label: string
  disabled?: boolean
  className?: string
}

/**
 * The kinds of post a network takes (`post_types` in the catalog: Instagram's
 * post, carousel, reel and story; Facebook's post and reel) as one segmented
 * choice. Nothing for a network with one kind.
 */
export function PostTypePicker({ platform, value, itemCount = 0, mediaKind, onChange, label, disabled, className }: PostTypePickerProps) {
  const intl = useIntl()
  const types = postTypes(platform)
  if (types.length < 2) return null
  return (
    <SegmentGroup
      aria-label={label}
      data-testid="post-type-picker"
      value={postTypeFor(platform, value, itemCount, mediaKind)?.id ?? null}
      onChange={onChange}
      disabled={disabled}
      className={className}
      options={types.map((type) => ({ value: type.id, label: postTypeLabel(intl, platform, type) }))}
    />
  )
}
