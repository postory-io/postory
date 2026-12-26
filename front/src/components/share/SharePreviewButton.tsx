"use client"

import { useState, type MouseEvent } from "react"
import { Check, Copy, ExternalLink, Loader2, Share2 } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { apiErrorText } from "@/lib/apiErrorText"
import { reportClientError } from "@/lib/reportClientError"
import { cn } from "@/lib/utils"
import {
  createShareLink,
  getShareLink,
  revokeShareLink,
  type PostShareLink,
} from "@/services/postShareLinks"

interface Props {
  postId: string
  /** The trigger's classes: the calendar card passes its round 24px control. */
  className?: string
  /** The words beside the icon (the composer's header); else the icon alone, named by its tooltip. */
  withLabel?: boolean
  /** The composer has edits not saved yet: the link shows the saved version. */
  unsaved?: boolean
}

/**
 * "Share preview": a read-only link to the post anyone can open with no login.
 * The popover reads the post's live link when it
 * opens, makes one on request, copies it, and revokes it.
 */
export function SharePreviewButton({ postId, className, withLabel = false, unsaved = false }: Props) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const [link, setLink] = useState<PostShareLink | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)

  const label = intl.formatMessage({ id: "share_preview.button", defaultMessage: "Share preview" })
  const failed = intl.formatMessage({ id: "share_preview.failed", defaultMessage: "Couldn't update the preview link" })

  const onOpenChange = async (next: boolean) => {
    setOpen(next)
    setCopied(false)
    if (!next) return
    setLoading(true)
    try {
      setLink(await getShareLink(postId))
    } catch (error) {
      toast.error(failed, { description: apiErrorText(error, intl) })
      setOpen(false)
      reportClientError("Read preview link", error)
    } finally {
      setLoading(false)
    }
  }

  const run = async (action: () => Promise<void>) => {
    if (busy) return
    setBusy(true)
    try {
      await action()
    } catch (error) {
      toast.error(failed, { description: apiErrorText(error, intl) })
      reportClientError("Update preview link", error)
    } finally {
      setBusy(false)
    }
  }

  const create = () => run(async () => {
    setLink(await createShareLink(postId))
  })

  const revoke = () => run(async () => {
    await revokeShareLink(postId)
    setLink(null)
    toast.success(intl.formatMessage({ id: "share_preview.revoked", defaultMessage: "Link revoked. It no longer opens." }))
  })

  const copy = async () => {
    if (!link) return
    try {
      await navigator.clipboard.writeText(link.url)
    } catch {
      // The browser refused the clipboard (permission, insecure context): the
      // link stays in the field above, selectable by hand. Not our fault, so
      // not reported as an exception. An earlier copy's tick goes too.
      setCopied(false)
      toast.error(intl.formatMessage({
        id: "share_preview.copy_failed",
        defaultMessage: "Couldn't copy the link. Select it in the field and copy it.",
      }))
      return
    }
    setCopied(true)
    toast.success(intl.formatMessage({ id: "share_preview.copied", defaultMessage: "Link copied" }))
  }

  const stop = (e: MouseEvent) => e.stopPropagation()

  return (
    <Popover open={open} onOpenChange={(next) => { void onOpenChange(next) }}>
      {/* Words in sight need no hint: focus coming back from the panel would open one, and it would take the next Escape. */}
      <Tooltip canOpen={() => !withLabel}>
        <TooltipTrigger asChild>
          <PopoverTrigger asChild>
            <button type="button" aria-label={label} onClick={stop} className={className}>
              <Share2 className={withLabel ? "size-4" : "size-3"} strokeWidth={withLabel ? 2 : 2.5} />
              {/* The words stay for a screen reader on a phone, where only the icon shows. */}
              {withLabel && <span className="max-sm:sr-only">{label}</span>}
            </button>
          </PopoverTrigger>
        </TooltipTrigger>
        <TooltipContent side="top">{label}</TooltipContent>
      </Tooltip>
      <PopoverContent align="end" className="w-80 space-y-3 p-4" onClick={stop}>
        <div>
          <p className="text-sm font-semibold text-foreground">{label}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {intl.formatMessage({
              id: "share_preview.hint",
              defaultMessage: "Anyone with the link sees this post for each channel, read-only, with no login.",
            })}
          </p>
          {unsaved && (
            <p data-testid="share-preview-unsaved" className="mt-2 rounded-lg bg-wait/10 px-2 py-1.5 text-xs text-wait-text">
              {intl.formatMessage({
                id: "share_preview.unsaved",
                defaultMessage: "The link shows the last saved version. Save your changes to include them.",
              })}
            </p>
          )}
        </div>
        {loading ? (
          <div className="flex justify-center py-2" role="status">
            <Loader2 className="size-4 animate-spin text-muted-foreground" />
          </div>
        ) : link ? (
          <>
            <div className="flex items-center gap-1.5">
              <input
                readOnly
                value={link.url}
                aria-label={intl.formatMessage({ id: "share_preview.url_label", defaultMessage: "Preview link" })}
                onFocus={(e) => e.currentTarget.select()}
                className="ph-no-capture min-w-0 flex-1 rounded-xl border border-line2 bg-background px-2 py-1.5 font-mono text-xs text-foreground"
              />
              <Button type="button" size="sm" variant="outline" onClick={() => { void copy() }}>
                {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
                {intl.formatMessage({ id: "share_preview.copy", defaultMessage: "Copy" })}
              </Button>
            </div>
            <div className="flex items-center justify-between gap-2">
              <a
                href={link.url}
                target="_blank"
                rel="noopener noreferrer"
                className="tap-target inline-flex items-center gap-1 text-xs text-spot-text hover:underline"
              >
                <ExternalLink className="size-3" />
                {intl.formatMessage({ id: "share_preview.open", defaultMessage: "Open preview" })}
              </a>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => { void revoke() }}
                className={cn("text-xs text-block-text hover:bg-destructive/10")}
              >
                {intl.formatMessage({ id: "share_preview.revoke", defaultMessage: "Revoke link" })}
              </Button>
            </div>
          </>
        ) : (
          <Button type="button" size="sm" className="w-full" disabled={busy} onClick={() => { void create() }}>
            {busy && <Loader2 className="size-3.5 animate-spin" />}
            {intl.formatMessage({ id: "share_preview.create", defaultMessage: "Create link" })}
          </Button>
        )}
      </PopoverContent>
    </Popover>
  )
}
