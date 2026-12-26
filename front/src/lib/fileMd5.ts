import { createMD5 } from "hash-wasm"

import { readPicked } from "@/lib/fileChanged"

/** Read this much at a time: a 1 GB video never sits in memory whole. */
const CHUNK_BYTES = 8 * 1024 * 1024

/**
 * A file's MD5 as lowercase hex: what R2's ETag of the same bytes is when they
 * are PUT in one request, so the library can say "already there" before any
 * byte is sent. Read in chunks with WASM MD5.
 */
export async function fileMd5(file: Blob, signal?: AbortSignal): Promise<string> {
  const md5 = await createMD5()
  md5.init()
  for (let start = 0; start < file.size; start += CHUNK_BYTES) {
    signal?.throwIfAborted()
    md5.update(new Uint8Array(await readPicked(file.slice(start, start + CHUNK_BYTES))))
  }
  return md5.digest("hex")
}
