import analytics from "@/lib/analytics"

export function reportR2UploadFailure(
  err: Error,
  props: Record<string, unknown>
): void {
  try {
    analytics.captureException(err, {
      source: "frontend",
      error_origin: "media_upload",
      phase: "r2_put",
      online: typeof navigator !== "undefined" ? navigator.onLine : undefined,
      ...props,
    })
  } catch {
    // never throw from the reporter
  }
}
