"use client"

import { Pencil, Users } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"

interface PostVersionsBannerProps {
  /** Handles the post keeps a stored version for, e.g. ["@alice", "@bob"]. */
  handles: string[]
  /** Opens the composer where the versions are edited. */
  onEdit?: () => void
}

/**
 * A draft can carry per-account versions with no delivery attached (duplicate,
 * moved back to Drafts, restored). Without this line the card shows the Original
 * and the user edits text that will not be the text that goes out.
 */
export function PostVersionsBanner({ handles, onEdit }: PostVersionsBannerProps) {
  const intl = useIntl()
  if (handles.length === 0) return null
  return (
    <div className="flex items-center justify-between gap-2 rounded-md border border-border bg-muted/30 px-2.5 py-1.5">
      <p className="flex min-w-0 items-center gap-1.5 text-[11px] text-muted-foreground">
        <Users className="size-3 shrink-0" />
        <span className="truncate">
          {intl.formatMessage(
            { id: "composer.account.versions_for", defaultMessage: "Versions for {handles}" },
            { handles: handles.join(", ") },
          )}
        </span>
      </p>
      {onEdit && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={(event) => {
            event.stopPropagation()
            onEdit()
          }}
          className="h-6 shrink-0 gap-1 px-1.5 text-[11px]"
        >
          <Pencil className="size-3" />
          {intl.formatMessage({ id: "composer.account.edit_versions", defaultMessage: "Edit versions" })}
        </Button>
      )}
    </div>
  )
}
