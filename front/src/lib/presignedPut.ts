/**
 * The PUT half of every two-phase upload (presign -> PUT -> confirm).
 *
 * Extracted from `services/feedback.ts::uploadFeedbackFile`. `XMLHttpRequest` rather than `fetch` because upload progress is the
 * only reason this is not a one-line `fetch(url, { method: "PUT" })` — and it
 * is why MSW never sees these requests (tests drive them through
 * `@/test/fakes/xhr`).
 *
 * The caller owns the headers. R2 signs the exact header set the URL was
 * presigned with, so one extra header — or a `Content-Type` that disagrees with
 * the presign — is a 403 from the bucket, not a validation error from us.
 *
 * Nothing here reports: `onError` hands the error and the HTTP status back so
 * each pipeline keeps its own product analytics context (`surface`, mime, size).
 */

import { FileChangedError, fileChangedOr } from "@/lib/fileChanged"

export interface PresignedPutParams {
  /** The presigned URL. */
  url: string;
  /** The bytes to send. */
  body: Blob;
  signal?: AbortSignal;
  /** Sent verbatim, in insertion order. */
  headers?: Record<string, string>;
  /** 0..100, only while the browser reports a computable length. */
  onProgress?: (percent: number) => void;
  /**
   * Called just before the promise rejects. `httpStatus` is 0 for a
   * network-level failure (the invisible R2 failure mode, T52) and the real
   * status for a rejected PUT. Never for a file that changed under the upload:
   * the promise rejects with `FileChangedError`, which is no failure of ours.
   */
  onError?: (err: Error, httpStatus: number) => void;
}

/** Resolves once the bucket answered 2xx. Never resolves on a rejected PUT. */
export function presignedPut({
  url,
  body,
  headers,
  signal,
  onProgress,
  onError,
}: PresignedPutParams): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    if (signal?.aborted) {
      reject(new DOMException("Upload cancelled", "AbortError"));
      return;
    }
    xhr.open("PUT", url);
    const abort = () => xhr.abort();
    signal?.addEventListener("abort", abort, { once: true });
    xhr.onloadend = () => signal?.removeEventListener("abort", abort);
    xhr.onabort = () => reject(new DOMException("Upload cancelled", "AbortError"));
    for (const [name, value] of Object.entries(headers ?? {})) {
      xhr.setRequestHeader(name, value);
    }

    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) {
        onProgress(Math.round((e.loaded / e.total) * 100));
      }
    };

    const failed = (err: Error) => {
      onError?.(err, xhr.status);
      reject(err);
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve();
      } else {
        failed(new Error(`Upload failed with status ${xhr.status}`));
      }
    };

    // A file that changed after the pick fails here too, as a network error: the
    // browser stops sending it. Only reading it again tells the two apart.
    xhr.onerror = () => {
      const lost = new Error("Upload failed");
      void fileChangedOr(lost, body).then((err) => (err instanceof FileChangedError ? reject(err) : failed(lost)));
    };
    xhr.send(body);
  });
}
