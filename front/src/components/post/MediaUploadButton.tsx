"use client"

import { useRef, useState } from "react"
import { ImageIcon } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipTrigger, TooltipContent } from "@/components/ui/tooltip"
import { ALL_ACCEPT } from "@/lib/mediaTypes"

/** The files an upload accepts (the composer's Media menu opens the same picker). */
export const MEDIA_ACCEPT = ALL_ACCEPT

interface MediaUploadButtonProps {
  onFiles: (files: File[]) => void
  mediaCount: number
  maxCount?: number
  disabled?: boolean
  tooltip?: string
  /**
   * Called right before the native file dialog opens. Lets a parent suppress
   * focus-loss side effects (e.g. a blur-driven "collapse thread editor") that
   * would otherwise tear down this button while the picker is open.
   */
  onPickStart?: () => void
}

export function MediaUploadButton({
  onFiles,
  mediaCount,
  maxCount = 10,
  disabled = false,
  tooltip,
  onPickStart,
}: MediaUploadButtonProps) {
  const intl = useIntl()
  const inputRef = useRef<HTMLInputElement>(null)
  const [tooltipOpen, setTooltipOpen] = useState(false)
  const suppressRef = useRef(false)

  const handleClick = () => {
    setTooltipOpen(false)
    suppressRef.current = true
    onPickStart?.()
    inputRef.current?.click()
  }

  const handleTooltipChange = (open: boolean) => {
    if (open && suppressRef.current) {
      suppressRef.current = false
      return
    }
    setTooltipOpen(open)
  }

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files
    if (files && files.length > 0) {
      onFiles(Array.from(files))
    }
    // Reset so same file can be re-selected
    e.target.value = ""
  }

  return (
    <>
      <input
        data-testid="media-file-input"
        ref={inputRef}
        type="file"
        accept={MEDIA_ACCEPT}
        multiple
        className="hidden"
        onChange={handleChange}
      />
      <Tooltip open={tooltipOpen} onOpenChange={handleTooltipChange}>
        <TooltipTrigger asChild>
          {/* span wrapper: a disabled <button> swallows hover events, so the
              tooltip (e.g. the ghost-post reason) wouldn't fire without it. */}
          <span className="inline-flex">
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={handleClick}
              disabled={disabled || mediaCount >= maxCount}
              aria-label={intl.formatMessage({ id: "posts.card.add_media", defaultMessage: "Add media" })}
              className="text-muted-foreground hover:text-foreground relative"
            >
              <ImageIcon className="size-4" />
              {mediaCount > 0 && (
                <span className="absolute -top-1 -right-1 flex size-3.5 items-center justify-center rounded-full bg-accent font-mono text-[8px] text-accent-foreground">
                  {mediaCount}
                </span>
              )}
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent>{tooltip || intl.formatMessage({ id: "posts.card.upload_media", defaultMessage: "Upload media" })}</TooltipContent>
      </Tooltip>
    </>
  )
}
