/**
 * The picked file is not the file on the disk any more: still being downloaded or
 * exported, saved over, moved or deleted. A browser gives a page the bytes as they
 * were at the pick, so every later read of that pick fails and only choosing the
 * file again helps. No defect of ours: it is worded for the user, never reported
 * (a video picked while it was being saved read "Upload failed", then
 * "damaged").
 */
export class FileChangedError extends Error {
  constructor(options?: { cause?: unknown }) {
    super("The file changed after it was chosen", options)
    this.name = "FileChangedError"
  }
}

/** What a browser throws when it reads a pick whose file changed (NotReadable) or is gone (NotFound). */
const isStaleRead = (error: unknown) => {
  const name = (error as { name?: unknown } | null)?.name
  return name === "NotReadableError" || name === "NotFoundError"
}

/** A read of a picked file; `FileChangedError` when the file is no longer the one picked. */
export async function readPicked(blob: Blob): Promise<ArrayBuffer> {
  try {
    return await blob.arrayBuffer()
  } catch (error) {
    throw isStaleRead(error) ? new FileChangedError({ cause: error }) : error
  }
}

/** Why sending `blob` failed: `FileChangedError` when it no longer reads, else `error` as it was. */
export async function fileChangedOr(error: unknown, blob: Blob): Promise<unknown> {
  try {
    await readPicked(blob.slice(0, 1))
    return error
  } catch (readError) {
    return readError instanceof FileChangedError ? readError : error
  }
}
