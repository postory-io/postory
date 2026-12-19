/**
 * `File` objects with a FAKE size.
 *
 * The size boundaries this app enforces (16 MB resumable, the 4 GB video cap) —
 * you cannot allocate those in a test, so `size` is redefined on a tiny real File.
 * Everything else about the object is genuine, so `FormData`, `FileReader` and
 * the mime sniffing all behave normally.
 *
 * Three call shapes are accepted because the specs use three:
 *   makeFile("clip.mov", "video/quicktime", 120e6)
 *   makeFile("clip.mov", { type: "video/quicktime", size: 120e6 })
 *   makeFile({ name: "clip.mov", type: "video/quicktime", size: 120e6 })
 */
export interface FileSpec {
  name?: string;
  type?: string;
  size?: number;
  content?: string;
}

export function makeFile(spec?: FileSpec): File;
export function makeFile(name: string, spec?: Omit<FileSpec, "name">): File;
export function makeFile(name: string, type: string, size?: number): File;
export function makeFile(
  a?: string | FileSpec,
  b?: string | Omit<FileSpec, "name">,
  c?: number,
): File {
  let spec: FileSpec;
  if (typeof a === "object" || a === undefined) {
    spec = { ...(a ?? {}) };
  } else if (typeof b === "string") {
    spec = { name: a, type: b, size: c };
  } else {
    spec = { name: a, ...(b ?? {}) };
  }

  const name = spec.name ?? "file.bin";
  const type = spec.type ?? "";
  const content = spec.content ?? "x";
  const file = new File([content], name, { type });
  if (spec.size !== undefined) {
    Object.defineProperty(file, "size", { value: spec.size, configurable: true });
  }
  return file;
}

/* ------------------------------------------------------------------ *
 * Presets — the shapes that hit a real branch
 * ------------------------------------------------------------------ */

export const pngFile = (size = 120_000, name = "photo.png") =>
  makeFile(name, { type: "image/png", size });

export const jpegFile = (size = 120_000, name = "photo.jpg") =>
  makeFile(name, { type: "image/jpeg", size });

export const gifFile = (size = 2_000_000, name = "loop.gif") =>
  makeFile(name, { type: "image/gif", size });

/**
 * A .mov the browser reports with an EMPTY type — the case `resolveMediaFile`
 * has to re-wrap by extension. Safari does this routinely.
 */
export const movFileNoType = (size = 8_000_000, name = "clip.mov") =>
  makeFile(name, { type: "", size });

export const mp4File = (size = 8_000_000, name = "clip.mp4") =>
  makeFile(name, { type: "video/mp4", size });

/** Over the free plan's 100 MB video cap. */
export const bigVideoFile = (size = 120 * 1024 ** 2, name = "big.mp4") =>
  makeFile(name, { type: "video/mp4", size });

/** Over the paid plan's 1 GB cap. */
export const hugeVideoFile = (size = 1100 * 1024 ** 2, name = "huge.mp4") =>
  makeFile(name, { type: "video/mp4", size });

/** An unsupported type — must be rejected before any upload starts. */
export const pdfFile = (size = 50_000, name = "doc.pdf") =>
  makeFile(name, { type: "application/pdf", size });

/** §32 spells these `imageFile(bytes, name)` / `videoFile(bytes)`. */
export const imageFile = (sizeBytes = 120_000, name = "a.png") => pngFile(sizeBytes, name);
export const videoFile = (sizeBytes = 8_000_000, name = "a.mp4") => mp4File(sizeBytes, name);

/** A DataTransfer-style file list for paste/drop handlers. */
export function makeFileList(files: File[]): FileList {
  const list = {
    length: files.length,
    item: (i: number) => files[i] ?? null,
    [Symbol.iterator]: function* () {
      yield* files;
    },
  } as unknown as FileList;
  files.forEach((f, i) => {
    (list as unknown as Record<number, File>)[i] = f;
  });
  return list;
}
