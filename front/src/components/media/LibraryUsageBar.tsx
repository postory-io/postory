"use client"

import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import type { MediaLibraryUsage } from "@/services/mediaLibrary"

import { formatBytes } from "./useMediaLibrary"

interface Props {
  usage: MediaLibraryUsage
  /**
   * Opens the "more space" purchase (plan stage 3, task E). Absent until that
   * flow exists: no button is drawn without it.
   */
  onGetMoreSpace?: () => void
  /**
   * The page's always-there way into "Library space", drawn beside the label:
   * "Get more space", or "Manage space" once a size is bought. Absent in the
   * composer's picker (kept light) and while the full line or the banner carries it.
   */
  spaceLink?: { bought: boolean; onClick: () => void }
}

/** The library has no room left: stored bytes reach the limit, or pass it. */
export function libraryFull(usage: MediaLibraryUsage): boolean {
  return usage.over_limit || (usage.max_bytes !== null && usage.bytes >= usage.max_bytes)
}

/**
 * The library's space: "used / limit" over a bar, red with a plain line once
 * new files can no longer be saved. The file count is never shown.
 */
export function LibraryUsageBar({ usage, onGetMoreSpace, spaceLink }: Props) {
  const intl = useIntl()
  const full = libraryFull(usage)
  const label = intl.formatMessage({ id: "media_library.space_label", defaultMessage: "Media library space" })
  const heading = (
    <span className="flex min-w-0 flex-wrap items-baseline gap-x-3">
      <span className="text-dim">{label}</span>
      {spaceLink && (
        <Button variant="link" className="h-auto p-0 text-spot-text underline" onClick={spaceLink.onClick} data-testid="library-space-link">
          {spaceLink.bought
            ? intl.formatMessage({ id: "media_storage.settings_manage", defaultMessage: "Manage space" })
            : intl.formatMessage({ id: "media_library.get_more_space", defaultMessage: "Get more space" })}
        </Button>
      )}
    </span>
  )
  const max = usage.max_bytes
  // Not limited: what is stored, with no bar against a room there isn't.
  if (max === null) {
    return (
      <div className="flex items-baseline justify-between gap-3 text-sm" data-testid="library-usage">
        {heading}
        <span className="shrink-0 whitespace-nowrap tabular-nums text-foreground">{formatBytes(intl, usage.bytes)}</span>
      </div>
    )
  }
  const percent = max > 0 ? Math.min(100, Math.round((usage.bytes / max) * 100)) : 100
  return (
    <div className="flex flex-col gap-1.5" data-testid="library-usage" data-full={full || undefined}>
      <div className="flex items-baseline justify-between gap-3 text-sm">
        {heading}
        <span className={cn("shrink-0 whitespace-nowrap tabular-nums", full ? "font-medium text-danger" : "text-foreground")}>
          {intl.formatMessage(
            { id: "media_library.usage", defaultMessage: "{used} / {max}" },
            { used: formatBytes(intl, usage.bytes), max: formatBytes(intl, max) },
          )}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="h-[3px] w-full overflow-hidden bg-muted"
      >
        {/* Neutral grey while there is room; red from 80% so a filling library is seen early. */}
        <div className={cn("h-full", full || percent >= 80 ? "bg-danger" : "bg-[#a3a19a] dark:bg-[#dedada]")} style={{ width: `${percent}%` }} />
      </div>
      {/* Over the limit the banner above says it, with the date and the ways out. */}
      {full && !usage.over_limit && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-sm text-danger" role="status">
            {intl.formatMessage({
              id: "media_library.full_hint",
              defaultMessage: "Your library is full. New files aren't saved until you free up space.",
            })}
          </p>
          {onGetMoreSpace && (
            <Button size="sm" variant="outline" onClick={onGetMoreSpace}>
              {intl.formatMessage({ id: "media_library.get_more_space", defaultMessage: "Get more space" })}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
