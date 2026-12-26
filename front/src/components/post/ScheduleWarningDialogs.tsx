"use client"

import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"

/* ─── Archive Warning (3 options) ─── */

/* ─── Archive Warning ───
   Archiving always cancels what is still queued: an archived post must never
   keep a live delivery (it would be invisible in Scheduled yet still fire and
   still count on the badge). So there is no "just archive" — only confirm. */

interface ArchiveScheduleWarningProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  scheduledCount: number
  publishingCount?: number
  /** Said after the description (the composer's unsaved edits). */
  note?: string | null
  onArchiveAndCancel: () => void
  isLoading: boolean
}

export function ArchiveScheduleWarning({
  open,
  onOpenChange,
  scheduledCount,
  publishingCount = 0,
  note,
  onArchiveAndCancel,
  isLoading,
}: ArchiveScheduleWarningProps) {
  const { formatMessage } = useIntl()
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{formatMessage({ id: "schedule_warning.archive_title", defaultMessage: "Archive scheduled post?" })}</AlertDialogTitle>
          <AlertDialogDescription>
            {publishingCount > 0
              ? formatMessage(
                {
                  id: "schedule_warning.archive_publishing",
                  defaultMessage: "{count, plural, one {# delivery is publishing right now and may still go live. We’ll ask it to stop; the post stays here until publishing resolves.} other {# deliveries are publishing right now and may still go live. We’ll ask them to stop; the post stays here until publishing resolves.}}",
                },
                { count: publishingCount },
              )
              : formatMessage(
                {
                  id: "schedule_warning.archive_cancels",
                  defaultMessage: "{count, plural, =0 {Archiving cancels its scheduled delivery.} one {Archiving cancels its scheduled delivery.} other {Archiving cancels its # scheduled deliveries.}} The post stays in Archive and can be scheduled again later.",
                },
                { count: scheduledCount },
              )}
            {note ? ` ${note}` : ""}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter className="!flex-col gap-2">
          <Button variant="destructive" onClick={onArchiveAndCancel} disabled={isLoading}>
            {isLoading && <Loader2 className="size-4 animate-spin mr-1.5" />}
            {publishingCount > 0
              ? formatMessage({ id: "schedule_warning.request_stop", defaultMessage: "Request stop" })
              : formatMessage({ id: "schedule_warning.cancel_and_archive", defaultMessage: "Cancel deliveries & archive" })}
          </Button>
          <AlertDialogCancel disabled={isLoading}>{formatMessage({ id: "schedule_warning.keep", defaultMessage: "Keep" })}</AlertDialogCancel>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/* ─── Post Now Warning (3 options) ─── */

interface PostNowScheduleWarningProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  scheduledCount: number
  publishingCount?: number
  onPostNow: () => void
  onPostAndCancel: () => void
  isLoading: boolean
}

export function PostNowScheduleWarning({
  open,
  onOpenChange,
  scheduledCount,
  publishingCount = 0,
  onPostNow,
  onPostAndCancel,
  isLoading,
}: PostNowScheduleWarningProps) {
  const { formatMessage } = useIntl()
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{formatMessage({ id: "schedule_warning.post_now_title", defaultMessage: "Publish now?" })}</AlertDialogTitle>
          <AlertDialogDescription>
            {formatMessage(
              {
                id: "schedule_warning.post_now_active",
                defaultMessage: "{count, plural, =0 {This post has # active delivery.} one {This post has # active delivery.} other {This post has # active deliveries.}}",
              },
              { count: scheduledCount },
            )}
            {" "}
            {publishingCount > 0
              ? formatMessage(
                {
                  id: "schedule_warning.post_now_publishing",
                  defaultMessage: "{count, plural, one {# already is publishing and may still go live.} other {# already are publishing and may still go live.}} Starting another publish could create a duplicate.",
                },
                { count: publishingCount },
              )
              : formatMessage({
                id: "schedule_warning.post_now_keep",
                defaultMessage: "You can publish now and keep them — the post stays in Scheduled until they go out — or cancel them and publish once.",
              })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter className="!flex-col gap-2">
          <Button variant="destructive" onClick={onPostAndCancel} disabled={isLoading}>
            {isLoading && <Loader2 className="size-4 animate-spin mr-1.5" />}
            {publishingCount > 0
              ? formatMessage({ id: "schedule_warning.cancel_request_stop", defaultMessage: "Cancel & Request Stop" })
              : formatMessage({ id: "schedule_warning.post_and_cancel", defaultMessage: "Publish & cancel deliveries" })}
          </Button>
          <Button variant="outline" onClick={onPostNow} disabled={isLoading}>
            {formatMessage({ id: "schedule_warning.post_keep_deliveries", defaultMessage: "Publish now, keep deliveries" })}
          </Button>
          <AlertDialogCancel disabled={isLoading}>{formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
