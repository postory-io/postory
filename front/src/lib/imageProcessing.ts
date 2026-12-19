const MAX_DIMENSION = 2160

/** Why an image can't be prepared for upload: the browser can't decode it, or it stays over the size cap. */
export type ImageProcessingCode = "image_unreadable" | "image_too_large"

/** A file the browser can't get ready to upload, by its code (never its message). */
export class ImageProcessingError extends Error {
  readonly code: ImageProcessingCode
  constructor(code: ImageProcessingCode, message: string, options?: { cause?: unknown }) {
    super(message, options)
    this.name = "ImageProcessingError"
    this.code = code
  }
}

/**
 * Resize image to max 2160px if larger. Returns original file if no resize needed.
 */
export async function processImage(file: File): Promise<File> {
  if (!file.type.startsWith("image/") || file.type === "image/gif") {
    return file
  }

  let bitmap: ImageBitmap
  try {
    bitmap = await createImageBitmap(file)
  } catch (error) {
    // A damaged or mislabelled file: the browser can't decode it (DOMException).
    throw new ImageProcessingError("image_unreadable", `${file.name} can't be decoded as an image`, { cause: error })
  }
  const { width, height } = bitmap

  if (width <= MAX_DIMENSION && height <= MAX_DIMENSION) {
    bitmap.close()
    return file
  }

  let newWidth = width
  let newHeight = height

  if (width >= height) {
    newWidth = MAX_DIMENSION
    newHeight = Math.round((height / width) * MAX_DIMENSION)
  } else {
    newHeight = MAX_DIMENSION
    newWidth = Math.round((width / height) * MAX_DIMENSION)
  }

  const canvas = new OffscreenCanvas(newWidth, newHeight)
  const ctx = canvas.getContext("2d")!
  ctx.drawImage(bitmap, 0, 0, newWidth, newHeight)
  bitmap.close()

  // Keep original format where possible
  const outputType = file.type === "image/png" ? "image/png" : file.type
  const blob = await canvas.convertToBlob({ type: outputType, quality: 1 })

  return new File([blob], file.name, { type: file.type })
}

/** The photo's centre square, at most `side` px a side, small enough to send inside a JSON body. */
export async function squareImage(file: File, side: number): Promise<Blob> {
  let bitmap: ImageBitmap
  try {
    bitmap = await createImageBitmap(file)
  } catch (error) {
    throw new ImageProcessingError("image_unreadable", `${file.name} can't be decoded as an image`, { cause: error })
  }
  const crop = Math.min(bitmap.width, bitmap.height)
  const out = Math.min(crop, side)
  const canvas = new OffscreenCanvas(out, out)
  const ctx = canvas.getContext("2d")!
  ctx.imageSmoothingQuality = "high"
  ctx.drawImage(bitmap, (bitmap.width - crop) / 2, (bitmap.height - crop) / 2, crop, crop, 0, 0, out, out)
  bitmap.close()
  // Safari can't write WebP and answers with a PNG: the server takes both.
  return canvas.convertToBlob({ type: "image/webp", quality: 0.92 })
}
