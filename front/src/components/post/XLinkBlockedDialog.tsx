"use client"

import type { useXLinkPriceAcknowledgement } from "@/components/post/useXLinkPriceAcknowledgement"

/** The open edition charges no fee for a link on X, so nothing opens this; the cloud's copy is the real dialog. */
export function XLinkBlockedDialog(_props: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onMoveLinkToReply?: () => void
  onKeepLink?: () => void
  pricing?: Pick<ReturnType<typeof useXLinkPriceAcknowledgement>, "price" | "failed" | "retry" | "eligibleCount" | "targetCount"> & { dismiss?: () => void }
}) {
  return null
}
