"use client"

import { AlertCircle, Check, Loader2, X } from "lucide-react"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

import type { UploadItem, UploadStatus } from "./useLibraryUploads"
import { Hint } from "@/components/ui/tooltip"

interface Props {
  items: UploadItem[]
  busy: boolean
  onCancel: (key: string) => void
  onRetry: (key: string) => void
  onRemove: (key: string) => void
  onCancelQueued: () => void
  onClear: () => void
}

/** What needs a look first: the file going up, then the failed ones; the finished ones last. */
const ORDER: Record<UploadStatus, number> = { uploading: 0, failed: 1, queued: 2, done: 3, cancelled: 4 }

/** The batch in one line ("10 uploaded, 4 failed"), then each file: its progress, its failure, a cancel while it waits. */
export function LibraryUploadQueue({ items, busy, onCancel, onRetry, onRemove, onCancelQueued, onClear }: Props) {
  const intl = useIntl()
  if (!items.length) return null
  const count = (status: UploadStatus) => items.filter((item) => item.status === status).length
  const queued = count("queued")
  const duplicates = items.filter((item) => item.status === "done" && item.duplicate).length
  const left = queued + count("uploading")
  const summary = [
    left && intl.formatMessage({ id: "media_library.uploads_left", defaultMessage: "{count} left to upload" }, { count: left }),
    count("done") - duplicates && intl.formatMessage({ id: "media_library.uploads_done", defaultMessage: "{count} uploaded" }, { count: count("done") - duplicates }),
    duplicates && intl.formatMessage({ id: "media_library.uploads_duplicate", defaultMessage: "{count} already in your library" }, { count: duplicates }),
    count("failed") && intl.formatMessage({ id: "media_library.uploads_failed", defaultMessage: "{count} failed" }, { count: count("failed") }),
    count("cancelled") && intl.formatMessage({ id: "media_library.uploads_cancelled", defaultMessage: "{count} cancelled" }, { count: count("cancelled") }),
  ].filter((part): part is string => !!part)
  const rows = [...items].sort((a, b) => ORDER[a.status] - ORDER[b.status])
  return (
    <div className="flex flex-col gap-1.5 rounded-xl border border-line2 p-2" data-testid="library-upload-queue">
      {items.length > 1 && (
        <p role="status" className="px-0.5 text-sm font-medium tabular-nums" data-testid="library-upload-summary">
          {intl.formatList(summary, { type: "unit" })}
        </p>
      )}
      <ul className="flex max-h-40 flex-col gap-1 overflow-y-auto">
        {rows.map((item) => (
          <li key={item.key} className="flex min-w-0 items-center gap-2 text-sm" data-status={item.status}>
            <span className="flex size-4 shrink-0 items-center justify-center" aria-hidden>
              {item.status === "uploading" && <Loader2 className="size-4 animate-spin" />}
              {item.status === "done" && <Check className="size-4 text-spot-text" />}
              {item.status === "failed" && <AlertCircle className="size-4 text-danger" />}
            </span>
            <span className="min-w-0 flex-1">
              <Hint content={item.name} clipped>
                <span className={cn("block truncate", item.status === "cancelled" && "text-dim line-through")}>{item.name}</span>
              </Hint>
              {item.status === "failed" && item.error && <span className="block text-xs text-danger">{item.error}</span>}
              {item.duplicateElsewhere && <span className="block text-xs text-dim">
                {intl.formatMessage({ id: "media_library.upload_duplicate_elsewhere", defaultMessage: "The original stayed in its current location." })}
              </span>}
            </span>
            <span className="shrink-0 text-xs text-dim tabular-nums">
              {item.status === "queued" && intl.formatMessage({ id: "media_library.upload_queued", defaultMessage: "Waiting" })}
              {item.status === "uploading" && (item.preparing
                ? intl.formatMessage({ id: "media_library.upload_preparing", defaultMessage: "Preparing…" })
                : intl.formatMessage({ id: "media_library.uploading", defaultMessage: "Uploading… {progress}%" }, { progress: item.progress }))}
              {item.status === "done" && (item.duplicate
                ? intl.formatMessage({ id: "media_library.upload_duplicate", defaultMessage: "Already in your library" })
                : intl.formatMessage({ id: "media_library.upload_done", defaultMessage: "Uploaded" }))}
              {item.status === "cancelled" && intl.formatMessage({ id: "media_library.upload_cancelled", defaultMessage: "Cancelled" })}
            </span>
            {item.status === "failed" && item.retryable && (
              <Button type="button" variant="ghost" size="sm" onClick={() => onRetry(item.key)}>
                {intl.formatMessage({ id: "media_library.retry", defaultMessage: "Try again" })}
              </Button>
            )}
            {item.status === "failed" && !item.retryable && (
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                onClick={() => onRemove(item.key)}
                aria-label={intl.formatMessage({ id: "media_library.remove_upload", defaultMessage: "Remove {name}" }, { name: item.name })}
              >
                <X className="size-4" aria-hidden />
              </Button>
            )}
            {(item.status === "queued" || item.status === "uploading") && (
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                onClick={() => onCancel(item.key)}
                aria-label={intl.formatMessage({ id: "media_library.cancel_upload", defaultMessage: "Cancel {name}" }, { name: item.name })}
              >
                <X className="size-4" aria-hidden />
              </Button>
            )}
          </li>
        ))}
      </ul>
      <div className="flex justify-end gap-2">
        {queued > 1 && (
          <Button type="button" variant="ghost" size="sm" onClick={onCancelQueued}>
            {intl.formatMessage({ id: "media_library.cancel_queued", defaultMessage: "Cancel the rest" })}
          </Button>
        )}
        {!busy && (
          <Button type="button" variant="ghost" size="sm" onClick={onClear}>
            {intl.formatMessage({ id: "media_library.clear_uploads", defaultMessage: "Clear" })}
          </Button>
        )}
      </div>
    </div>
  )
}
