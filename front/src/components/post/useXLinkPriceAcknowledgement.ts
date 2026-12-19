"use client"

import { useCallback, useEffect } from "react"
import { usePublicationPrice } from "@/components/post/usePublicationPrice"

export { usePublicationPrice }

/** A link on X needs no acknowledgement in this edition: the guard never stops a press. */
export function useXLinkPriceAcknowledgement({
  enabled, eligibleIds, targetCount, setOpen, loadPrice = true,
}: {
  enabled: boolean
  eligibleIds: readonly string[]
  targetCount: number
  setOpen: (open: boolean) => void
  proactive?: boolean
  loadPrice?: boolean
}) {
  const pricing = usePublicationPrice(enabled && loadPrice)
  const needsAcknowledgement = useCallback(() => false, [])
  const guard = useCallback((_then?: () => void) => false, [])
  const dismiss = useCallback(() => {}, [])
  const acknowledge = () => {}
  useEffect(() => { setOpen(false) }, [setOpen])
  return { ...pricing, eligibleIds, eligibleCount: eligibleIds.length, targetCount, acknowledge, guard, dismiss, needsAcknowledgement }
}
