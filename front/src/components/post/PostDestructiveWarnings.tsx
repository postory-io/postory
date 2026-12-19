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

/* ─── Delete permanently ───
   One click used to delete an archived post — and cascade away any row still
   attached to it. */

interface DeletePostWarningProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Rows still attached to the post that the delete would cascade away. */
  attachedRowCount?: number
  onConfirm: () => void
  isLoading?: boolean
}

export function DeletePostWarning({
  open,
  onOpenChange,
  attachedRowCount = 0,
  onConfirm,
  isLoading = false,
}: DeletePostWarningProps) {
  const intl = useIntl()
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{intl.formatMessage({ id: "posts.destructive.delete_title", defaultMessage: "Delete this post?" })}</AlertDialogTitle>
          <AlertDialogDescription>
            {attachedRowCount > 0
              ? intl.formatMessage(
                { id: "posts.destructive.delete_rows_desc", defaultMessage: "This also deletes {count, plural, one {# delivery record} other {# delivery records}} attached to it. This can’t be undone." },
                { count: attachedRowCount },
              )
              : intl.formatMessage({ id: "posts.destructive.cant_undo", defaultMessage: "This can’t be undone." })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter className="!flex-col gap-2">
          <Button variant="destructive" onClick={onConfirm} disabled={isLoading}>
            {isLoading && <Loader2 className="size-4 animate-spin mr-1.5" />}
            {intl.formatMessage({ id: "common.delete", defaultMessage: "Delete" })}
          </Button>
          <AlertDialogCancel disabled={isLoading}>{intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
