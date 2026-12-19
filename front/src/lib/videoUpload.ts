import type { IntlShape } from "react-intl"
import { toast } from "sonner"

import { videoSizeLimit } from "@/lib/mediaTypes"

/**
 * Video upload guard shared by the composer hooks
 * (`useMediaUpload`, `useSessionMediaUpload`, `useThreadComposer`).
 *
 * Returns `true` when the video is within the cap. ONE cap for everyone since
 * the 2026-08 pay-as-you-go sunset — there is no bigger tier to upgrade to, so
 * an oversized video gets a plain toast naming the hard limit, never a dialog.
 * The caller passes its `formatMessage` so the toast reads the user's locale.
 */
export function checkVideoWithinPlan(
  file: File,
  plan: string | null | undefined,
  formatMessage: IntlShape["formatMessage"],
): boolean {
  const limit = videoSizeLimit(plan)
  if (file.size <= limit) return true
  toast.error(formatMessage(
    { id: "composer.media.video_too_large", defaultMessage: "{name} exceeds the 4 GB video limit" },
    { name: file.name },
  ))
  return false
}
