"use client"

import { useEffect, useMemo, useState } from "react"
import { useIntl, type IntlShape } from "react-intl"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { reconnectChannel } from "@/components/connectors/reconnect"
import { platformLabel } from "@/components/post/scheduleRowInsight"
import { atHandle } from "@/lib/platformNames"
import {
  deleteFromPlatform,
  getPlatformDeletions,
  isDeletable,
  type PlatformDelivery,
} from "@/services/platformDeletions"

export interface DeleteFromPlatformDialogProps {
  postId: string
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Preselect only this account's copies; without it (and without
   *  `deliveryId`) every delivery that can be deleted is preselected. */
  connectionId?: string | null
  /** Preselect only this delivery (a calendar card is one delivery: the same
   *  account can hold two published copies of one post, on two days). */
  deliveryId?: string | null
  /** After a delete attempt, with every delivery's new state. */
  onDeleted?: (deliveries: PlatformDelivery[]) => void
}

/**
 * Confirm dialog for deleting a published post from its networks (step
 * 2): it names each account, says it cannot be undone, and lists the accounts
 * that cannot be deleted from and why (one to reconnect has the button). Loads the
 * post's deliveries itself, so any surface can mount it with a post id.
 */
export function DeleteFromPlatformDialog({ postId, open, onOpenChange, connectionId, deliveryId, onDeleted }: DeleteFromPlatformDialogProps) {
  const intl = useIntl()
  const [deliveries, setDeliveries] = useState<PlatformDelivery[] | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!open) return
    let live = true
    getPlatformDeletions(postId).then(
      (rows) => {
        if (!live) return
        setDeliveries(rows)
        setSelected(new Set(rows.filter((d) => isDeletable(d) && (deliveryId
          ? d.delivery_id === deliveryId
          : !connectionId || d.connection_id === connectionId))
          .map((d) => d.delivery_id)))
      },
      (err) => {
        if (!live) return
        setLoadFailed(true)
        console.error("Loading platform deletions failed", err)
      },
    )
    return () => { live = false }
  }, [open, postId, connectionId, deliveryId])

  // Closing forgets the list, so the next open loads it fresh.
  const setOpen = (next: boolean) => {
    if (busy) return
    if (!next) {
      setDeliveries(null)
      setLoadFailed(false)
    }
    onOpenChange(next)
  }

  const chosen = useMemo(
    () => (deliveries ?? []).filter((d) => selected.has(d.delivery_id) && isDeletable(d)),
    [deliveries, selected],
  )
  // Named from what is ticked only: with nothing ticked (still loading, or a
  // Threads card whose account can't be deleted from) the title stays neutral
  // rather than naming accounts the user did not pick.
  const platforms = intl.formatList(
    Array.from(new Set(chosen.map((d) => platformLabel(d.platform)))),
    { type: "conjunction" },
  )
  const anyThread = chosen.some((d) => d.parts_total > 1)

  const toggle = (id: string, on: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })
  }

  const confirm = async () => {
    const deliveryIds = chosen.map((d) => d.delivery_id)
    if (!deliveryIds.length) return
    setBusy(true)
    try {
      const rows = await deleteFromPlatform(postId, deliveryIds)
      setDeliveries(rows)
      onDeleted?.(rows)
      const mine = rows.filter((d) => chosen.some((c) => c.delivery_id === d.delivery_id))
      const failed = mine.filter((d) => d.status !== "deleted")
      if (failed.length === 0) {
        toast.success(intl.formatMessage(
          { id: "posts.platform_delete.done", defaultMessage: "Deleted from {platforms}" },
          { platforms },
        ))
        setDeliveries(null)
        onOpenChange(false)
      } else {
        setSelected(new Set(failed.filter(isDeletable).map((d) => d.delivery_id)))
        toast.error(failureText(intl, failed[0]))
      }
    } catch (err) {
      toast.error(intl.formatMessage({
        id: "posts.platform_delete.request_failed",
        defaultMessage: "Couldn't delete it. Check your connection and try again.",
      }))
      console.error("Delete from platform failed", err)
    } finally {
      setBusy(false)
    }
  }

  const title = chosen.length
    ? intl.formatMessage(
        { id: "posts.platform_delete.title", defaultMessage: "Delete from {platforms}?" },
        { platforms },
      )
    : intl.formatMessage({ id: "posts.platform_delete.title_none", defaultMessage: "Delete from the platforms?" })
  const confirmLabel = chosen.length
    ? intl.formatMessage(
        { id: "posts.platform_delete.confirm", defaultMessage: "Delete from {platforms}" },
        { platforms },
      )
    : intl.formatMessage({ id: "posts.platform_delete.confirm_none", defaultMessage: "Delete" })

  return (
    <AlertDialog open={open} onOpenChange={setOpen}>
      <AlertDialogContent onClick={(e) => e.stopPropagation()}>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>
            {intl.formatMessage({
              id: "posts.platform_delete.irreversible",
              defaultMessage: "This can't be undone. The post is removed from the channels you tick; it stays in Postory.",
            })}
            {anyThread ? " " + intl.formatMessage({
              id: "posts.platform_delete.thread_note",
              defaultMessage: "Every part goes, the first comment, finisher and Auto-plug reply included, newest first.",
            }) : null}
          </AlertDialogDescription>
        </AlertDialogHeader>

        {deliveries === null && !loadFailed ? (
          <div className="flex justify-center py-4" role="status">
            <Loader2 className="size-5 animate-spin text-muted-foreground" />
            <span className="sr-only">
              {intl.formatMessage({ id: "posts.platform_delete.loading", defaultMessage: "Loading channels…" })}
            </span>
          </div>
        ) : loadFailed ? (
          <p className="text-sm text-block-text">
            {intl.formatMessage({ id: "posts.platform_delete.load_failed", defaultMessage: "Couldn't load the channels. Close this and try again." })}
          </p>
        ) : deliveries && deliveries.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {intl.formatMessage({ id: "posts.platform_delete.nothing", defaultMessage: "This post isn't live on any channel." })}
          </p>
        ) : (
          <ul className="flex flex-col gap-2" aria-label={intl.formatMessage({ id: "posts.platform_delete.accounts", defaultMessage: "Channels" })}>
            {(deliveries ?? []).map((d) => {
              const deletable = isDeletable(d)
              const inputId = `platform-delete-${d.delivery_id}`
              const note = deliveryNote(intl, d)
              return (
                <li key={d.delivery_id} className="flex items-start gap-3 rounded-xl border border-line2 px-3 py-2">
                  <Checkbox
                    id={inputId}
                    checked={deletable && selected.has(d.delivery_id)}
                    disabled={!deletable || busy}
                    onCheckedChange={(v) => toggle(d.delivery_id, v === true)}
                    className="mt-0.5"
                  />
                  <label htmlFor={inputId} className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <span className="truncate text-sm font-medium">
                      {d.username || d.display_name
                        ? intl.formatMessage(
                            { id: "posts.platform_delete.account", defaultMessage: "{username} on {platform}" },
                            { username: atHandle(d.username, d.platform, d.display_name), platform: platformLabel(d.platform) },
                          )
                        : platformLabel(d.platform)}
                    </span>
                    {note ? <span className="text-xs text-muted-foreground">{note}</span> : null}
                  </label>
                  {d.connection_id && needsReconnect(d) ? (
                    <Button
                      variant="outline"
                      size="sm"
                      className="shrink-0 self-center"
                      disabled={busy}
                      onClick={() => {
                        setOpen(false)
                        reconnectChannel({ platform: d.platform, connectionId: d.connection_id }, "platform_delete")
                      }}
                    >
                      {intl.formatMessage({ id: "connectors.card.reconnect", defaultMessage: "Reconnect" })}
                    </Button>
                  ) : null}
                </li>
              )
            })}
          </ul>
        )}

        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>
            {intl.formatMessage({ id: "posts.platform_delete.keep", defaultMessage: "Keep it" })}
          </AlertDialogCancel>
          <AlertDialogAction
            disabled={busy || chosen.length === 0}
            onClick={(e) => { e.preventDefault(); void confirm() }}
            variant="danger"
            // Every ticked network by name: several of them wrap inside the button.
            className="h-auto min-h-10 min-w-0 shrink whitespace-normal py-2"
          >
            {busy ? <Loader2 className="size-4 animate-spin" /> : null}
            {confirmLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** A copy still live on an account that must be reconnected before it can be deleted. */
function needsReconnect(d: PlatformDelivery): boolean {
  return d.capability === "needs_reconnect" && (d.status === "published" || d.status === "partly_deleted")
}

/** The line under an account: why it can't be ticked, or how far it got. */
function deliveryNote(intl: IntlShape, d: PlatformDelivery): string | null {
  const platform = platformLabel(d.platform)
  if (d.status === "deleted") {
    return intl.formatMessage({ id: "posts.platform_delete.note_deleted", defaultMessage: "Already deleted" })
  }
  if (d.status === "in_flight") {
    return intl.formatMessage({ id: "posts.platform_delete.note_in_flight", defaultMessage: "Still publishing. Stop the rest first." })
  }
  if (d.capability === "not_available_yet") {
    return intl.formatMessage(
      { id: "posts.platform_delete.note_not_available", defaultMessage: "Deleting from {platform} isn't available yet" },
      { platform },
    )
  }
  if (d.capability === "needs_reconnect") {
    return intl.formatMessage({ id: "posts.platform_delete.note_reconnect", defaultMessage: "Reconnect this channel to delete from it" })
  }
  if (d.capability === "unsupported") {
    return intl.formatMessage({ id: "posts.platform_delete.note_unsupported", defaultMessage: "Can't be deleted from Postory" })
  }
  if (d.status === "partly_deleted") {
    const progress = intl.formatMessage(
      { id: "posts.platform_delete.note_partial", defaultMessage: "{deleted} of {total} parts deleted" },
      { deleted: d.parts_deleted, total: d.parts_total },
    )
    return d.failure_code ? `${progress}. ${failureText(intl, d)}` : progress
  }
  if (d.parts_total > 1) {
    return intl.formatMessage(
      { id: "posts.platform_delete.note_parts", defaultMessage: "{total} parts" },
      { total: d.parts_total },
    )
  }
  return null
}

function failureText(intl: IntlShape, d: PlatformDelivery): string {
  const platform = platformLabel(d.platform)
  switch (d.failure_code) {
    case "auth":
      return intl.formatMessage({ id: "posts.platform_delete.fail_auth", defaultMessage: "Reconnect the channel and try again." })
    case "rate_limited":
      return intl.formatMessage(
        { id: "posts.platform_delete.fail_rate_limited", defaultMessage: "{platform} asked us to slow down. Try again in a few minutes." },
        { platform },
      )
    case "forbidden":
      return intl.formatMessage(
        { id: "posts.platform_delete.fail_forbidden", defaultMessage: "{platform} refused to delete it." },
        { platform },
      )
    default:
      return intl.formatMessage(
        { id: "posts.platform_delete.fail_other", defaultMessage: "{platform} didn't delete it. Try again." },
        { platform },
      )
  }
}
