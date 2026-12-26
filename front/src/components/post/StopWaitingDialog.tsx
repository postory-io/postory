"use client"

import { useState } from "react"
import { useIntl, type IntlShape } from "react-intl"
import { toast } from "sonner"

import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { platformLabel } from "@/components/post/scheduleRowInsight"
import { apiErrorText } from "@/lib/apiErrorText"
import { atHandle } from "@/lib/platformNames"
import { stopWaiting, type WaitingDelivery } from "@/services/platformDeletions"

/** A menu's row for one delivery that still waits: "Stop the rest", or "Cancel upload", with its account when there are several. */
export function stopWaitingLabel(intl: IntlShape, d: WaitingDelivery, several: boolean): string {
  const label = d.what === "upload"
    ? intl.formatMessage({ id: "stop_waiting.upload", defaultMessage: "Cancel upload" })
    : intl.formatMessage({ id: "schedule_row.stop_rest", defaultMessage: "Stop the rest" })
  return several ? `${label} · ${d.username ? atHandle(d.username, d.network) : d.display_name ?? platformLabel(d.network)}` : label
}

/**
 * The confirm of a card's "Stop the rest" or "Cancel upload": a
 * thread's live parts stay and the rest is never sent; an upload the network holds
 * nothing of yet posts nothing. One that left between the menu and the click says
 * it may still go out.
 */
export function StopWaitingDialog({
  postId,
  delivery,
  onOpenChange,
  onStopped,
}: {
  postId: string
  /** The delivery to stop; null keeps the dialog closed. */
  delivery: WaitingDelivery | null
  onOpenChange: (open: boolean) => void
  onStopped: () => void
}) {
  const intl = useIntl()
  const [busy, setBusy] = useState(false)
  if (!delivery) return null
  const upload = delivery.what === "upload"
  const platform = platformLabel(delivery.network)

  const stop = async () => {
    setBusy(true)
    try {
      const { stopped } = await stopWaiting(postId, [delivery.delivery_id])
      if (stopped.length === 0) {
        toast.warning(intl.formatMessage({ id: "stop_waiting.sending", defaultMessage: "It was already being sent, so it may still go out." }))
      } else {
        toast.success(upload
          ? intl.formatMessage({ id: "stop_waiting.upload_done", defaultMessage: "Upload cancelled. Nothing was posted to {platform}." }, { platform })
          : intl.formatMessage({ id: "stop_waiting.rest_done", defaultMessage: "Stopped. What is already live stays up." }))
      }
      onOpenChange(false)
      onStopped()
    } catch (err) {
      toast.error(intl.formatMessage({ id: "stop_waiting.failed", defaultMessage: "Couldn’t stop it" }), { description: apiErrorText(err, intl) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <AlertDialog open onOpenChange={onOpenChange}>
      <AlertDialogContent data-testid="stop-waiting-dialog">
        <AlertDialogHeader>
          <AlertDialogTitle>
            {upload
              ? intl.formatMessage({ id: "stop_waiting.upload_title", defaultMessage: "Cancel this upload?" })
              : intl.formatMessage({ id: "schedule_row.stop_rest_title", defaultMessage: "Stop the rest of this thread?" })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {upload
              ? intl.formatMessage(
                  { id: "stop_waiting.upload_description", defaultMessage: "Nothing is posted to {platform} yet, and nothing will be. The post stays in Postory." },
                  { platform },
                )
              : intl.formatMessage(
                  {
                    id: "schedule_row.stop_rest_description",
                    defaultMessage:
                      "{count, plural, one {# part is already live on the platform and stays up.} other {# parts are already live on the platform and stay up.}} The rest won’t be sent, and the delivery keeps the record of what did go out.",
                  },
                  { count: delivery.published_parts },
                )}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>{intl.formatMessage({ id: "schedule_row.keep", defaultMessage: "Keep it" })}</AlertDialogCancel>
          <AlertDialogAction
            disabled={busy}
            onClick={(e) => {
              e.preventDefault() // open until the answer: a failure keeps it for another try
              void stop()
            }}
          >
            {stopWaitingLabel(intl, delivery, false)}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
