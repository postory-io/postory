import { FileChangedError } from "@/lib/fileChanged"
import { ImageProcessingError } from "@/lib/imageProcessing"
import { ApiError } from "@/services/api"
import { LibraryImageTooLarge } from "@/services/mediaLibrary"

/** A refusal the same file meets again on every try: over a size cap (413, or
 * the 8 MB check before upload), bytes the server will not take (422) or the
 * browser cannot decode, or a file that changed since it was picked. No defect: it is shown, never logged as an error, and
 * offers removal only — never a retry (the Media page queue and the composer). */
export function isFinalRefusal(err: unknown): boolean {
  return err instanceof LibraryImageTooLarge || err instanceof ImageProcessingError || err instanceof FileChangedError
    || (err instanceof ApiError && (err.status === 413 || err.status === 422))
}
