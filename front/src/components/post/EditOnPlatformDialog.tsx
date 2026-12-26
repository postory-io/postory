"use client"

import { useState } from "react"
import { useIntl } from "react-intl"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Textarea } from "@/components/ui/textarea"
import { platformLabel } from "@/components/post/scheduleRowInsight"
import { apiErrorText } from "@/lib/apiErrorText"
import { editOnPlatform, type PlatformDelivery } from "@/services/platformDeletions"

export interface EditOnPlatformDialogProps {
  postId: string
  /** The published delivery being edited (its live text prefills the box); null keeps the dialog shut. */
  delivery: PlatformDelivery | null
  onOpenChange: (open: boolean) => void
  /** After the platform took the edit (Postory's copy follows on the server). */
  onEdited?: (delivery: PlatformDelivery) => void
}

/**
 * Edit a published post's text on its platform (`edit_published`; Facebook
 * first): the live text in a box, "Update on Facebook" sends
 * it. The platform takes it first; only then the server updates Postory's copy.
 */
export function EditOnPlatformDialog({ postId, delivery, onOpenChange, onEdited }: EditOnPlatformDialogProps) {
  const [busy, setBusy] = useState(false)
  const setOpen = (next: boolean) => {
    if (busy) return
    onOpenChange(next)
  }
  return (
    <Dialog open={!!delivery} onOpenChange={setOpen}>
      <DialogContent className="grid-cols-1 sm:max-w-lg" onClick={(e) => e.stopPropagation()}>
        {/* Keyed by the delivery: each opened one starts from its own live text. */}
        {delivery && (
          <EditForm key={delivery.delivery_id} postId={postId} delivery={delivery} busy={busy} setBusy={setBusy}
            onClose={() => setOpen(false)} onEdited={(updated) => { onEdited?.(updated); onOpenChange(false) }} />
        )}
      </DialogContent>
    </Dialog>
  )
}

interface EditFormProps {
  postId: string
  delivery: PlatformDelivery
  busy: boolean
  setBusy: (busy: boolean) => void
  onClose: () => void
  onEdited: (delivery: PlatformDelivery) => void
}

function EditForm({ postId, delivery, busy, setBusy, onClose, onEdited }: EditFormProps) {
  const intl = useIntl()
  const [text, setText] = useState(delivery.text ?? "")
  const platform = platformLabel(delivery.platform)
  const unchanged = text.trim() === (delivery.text ?? "").trim()

  const submit = async () => {
    if (busy || !text.trim() || unchanged) return
    setBusy(true)
    try {
      const updated = await editOnPlatform(postId, delivery.delivery_id, text)
      toast.success(intl.formatMessage(
        { id: "posts.platform_edit.done", defaultMessage: "Updated on {platform}" },
        { platform },
      ))
      onEdited(updated)
    } catch (err) {
      toast.error(
        intl.formatMessage({ id: "posts.platform_edit.failed", defaultMessage: "Couldn't update it on {platform}" }, { platform }),
        { description: apiErrorText(err, intl) },
      )
      console.error("Edit on platform failed", err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>
          {intl.formatMessage({ id: "posts.platform_edit.title", defaultMessage: "Edit on {platform}" }, { platform })}
        </DialogTitle>
        <DialogDescription>
          {delivery.username ? `${delivery.username} · ` : ""}
          {intl.formatMessage({ id: "posts.platform_edit.hint", defaultMessage: "Changes the live post's text. Photos and video stay." })}
        </DialogDescription>
      </DialogHeader>
      <Textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        disabled={busy}
        rows={8}
        className="max-h-[50dvh]"
        data-testid="platform-edit-text"
        aria-label={intl.formatMessage({ id: "posts.platform_edit.text_label", defaultMessage: "Post text" })}
      />
      <DialogFooter>
        <Button variant="outline" onClick={onClose} disabled={busy}>
          {intl.formatMessage({ id: "posts.platform_edit.cancel", defaultMessage: "Cancel" })}
        </Button>
        <Button onClick={() => void submit()} disabled={busy || !text.trim() || unchanged} data-testid="platform-edit-submit">
          {busy && <Loader2 className="size-4 animate-spin" />}
          {intl.formatMessage({ id: "posts.platform_edit.submit", defaultMessage: "Update on {platform}" }, { platform })}
        </Button>
      </DialogFooter>
    </>
  )
}
