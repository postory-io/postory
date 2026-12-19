"use client"

import { useCallback, useContext } from "react"

import { resetAiImageModelsCache } from "@/components/media/useAiImageModels"
import { resetAiVideoModelsCache } from "@/components/media/useAiVideoGeneration"
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext"
import { noteSubscriptionAccountChanged } from "@/lib/subscriptionLogin"

/** After a sign-in or a logout: every model menu and account line reads the subscriptions again. */
export function useAccountChanged(): () => void {
  const reloadReferences = useContext(ReferenceDataContext)?.reloadQuietly
  return useCallback(() => {
    resetAiImageModelsCache()
    resetAiVideoModelsCache()
    noteSubscriptionAccountChanged()
    // A read already under way may predate the change: read once more after it.
    void reloadReferences?.().then(() => reloadReferences())
  }, [reloadReferences])
}
