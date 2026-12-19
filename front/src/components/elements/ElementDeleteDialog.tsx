"use client"

import { useState } from "react"
import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import type { Element } from "@/types/elements"

import { elementItemUses } from "./elementTokens"

/**
 * "Delete this element?" — Settings → Elements and the composer's gallery: its files stay in Media, and the
 * skills that name it are listed. `onDelete` deletes it; the dialog says how it went.
 */
export function ElementDeleteDialog({ item, skills, onClose, onDelete, onCloseAutoFocus }: {
  /** The element asked about; null: closed. */
  item: Element | null
  skills: ReadonlyArray<{ name: string; instructions: string }>
  onClose: () => void
  onDelete: (item: Element) => Promise<void>
  onCloseAutoFocus?: (event: Event) => void
}) {
  const intl = useIntl()
  const [busy, setBusy] = useState(false)
  const uses = item ? elementItemUses(item.slug, skills) : []

  const confirm = async () => {
    if (!item) return
    setBusy(true)
    try {
      await onDelete(item)
      onClose()
      toast.success(intl.formatMessage({ id: "elements.toast.deleted", defaultMessage: "Element deleted" }))
    } catch {
      toast.error(intl.formatMessage({ id: "elements.toast.delete_failed", defaultMessage: "Couldn’t delete the element. Try again." }))
    } finally {
      setBusy(false)
    }
  }

  return (
    <AlertDialog open={!!item} onOpenChange={(open) => { if (!open && !busy) onClose() }}>
      <AlertDialogContent onCloseAutoFocus={onCloseAutoFocus}>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {intl.formatMessage({ id: "elements.delete.title", defaultMessage: "Delete this element?" })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {intl.formatMessage(
              { id: "elements.delete.description", defaultMessage: "“{name}” and its @{slug} command will be deleted.{images, plural, =0 {} other { Its files stay in Media.}}" },
              { name: item?.name ?? "", slug: item?.slug ?? "", images: item?.images.filter((image) => image.available).length ?? 0 },
            )}
            {item && uses.length > 0 && (
              <span className="mt-2 block [overflow-wrap:anywhere]" data-testid="element-delete-used">
                {intl.formatMessage(
                  { id: "elements.used_in", defaultMessage: "Used in {names}. @{slug} will be plain text there." },
                  { names: intl.formatList(uses), slug: item.slug },
                )}
              </span>
            )}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>
            {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
          </AlertDialogCancel>
          <Button variant="destructive" onClick={() => void confirm()} disabled={busy} data-testid="element-confirm-delete">
            {busy && <Loader2 className="size-4 animate-spin" />}
            {intl.formatMessage({ id: "common.delete", defaultMessage: "Delete" })}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
