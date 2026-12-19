"use client"

import { Loader2 } from "lucide-react"
import { useId, useState } from "react"
import { useForm } from "react-hook-form"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { apiErrorText } from "@/lib/apiErrorText"
import { renameLibraryFile, type MediaAsset } from "@/services/mediaLibrary"

import { FILE_NAME_MAX, splitFileName } from "./fileName"

interface Props {
  asset: MediaAsset
  onClose: () => void
  /** The file under its new name. */
  onRenamed: (asset: MediaAsset) => void
}

/** Rename one library file (a photo, video or audio): its name in the field, its extension beside it, fixed. */
export function RenameFileDialog({ asset, onClose, onRenamed }: Props) {
  const intl = useIntl()
  const nameId = useId()
  const errorId = useId()
  const [error, setError] = useState<string | null>(null)
  const { name: current, extension } = splitFileName(asset.file_name)
  const { register, handleSubmit, formState } = useForm<{ name: string }>({ defaultValues: { name: current } })
  const { isSubmitting } = formState
  const nameError = error ?? formState.errors.name?.message
  const submit = handleSubmit(async ({ name }) => {
    setError(null)
    if (name.trim() === current) return onClose()
    try {
      const renamed = await renameLibraryFile(asset.id, name.trim())
      // The rest of the file as the list carries it (its posts are not in this answer).
      onRenamed({ ...asset, file_name: renamed.file_name })
      onClose()
    } catch (err) {
      setError(apiErrorText(err, intl) || intl.formatMessage({ id: "media_library.rename_file_failed", defaultMessage: "Couldn't rename this file. Try again." }))
      throw err
    }
  })
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !isSubmitting) onClose() }}>
      <DialogContent className="sm:max-w-md" aria-describedby={undefined} data-testid="rename-file-dialog">
        <DialogHeader>
          <DialogTitle>{intl.formatMessage({ id: "media_library.rename_file_title", defaultMessage: "Rename file" })}</DialogTitle>
        </DialogHeader>
        <form onSubmit={(event) => void submit(event).catch(() => undefined)} className="grid gap-4">
          <div className="grid gap-1.5 text-sm">
            <label htmlFor={nameId}>{intl.formatMessage({ id: "media_library.file_name", defaultMessage: "File name" })}</label>
            {/* A file name reads left to right in every language: its extension stays at its end. */}
            <div className="flex items-center gap-2" dir="ltr">
              <Input id={nameId} autoComplete="off" maxLength={FILE_NAME_MAX - extension.length} disabled={isSubmitting} aria-invalid={!!nameError}
                aria-describedby={nameError ? errorId : undefined} onFocus={(event) => event.currentTarget.select()}
                {...register("name", { validate: (name) => !!name.trim() || intl.formatMessage({ id: "media_library.file_name_required", defaultMessage: "Enter a file name." }) })} />
              {extension && <span className="shrink-0 text-dim" data-testid="rename-file-extension">{extension}</span>}
            </div>
          </div>
          {nameError && <p id={errorId} role="alert" className="text-sm text-danger">{nameError}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={isSubmitting}>
              {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
            </Button>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {intl.formatMessage({ id: "media_library.rename_folder_save", defaultMessage: "Save name" })}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
