"use client"

import { useContext, useEffect, useState } from "react"
import { AuthContext } from "@/contexts/AuthContext"

import { reportClientError } from "@/lib/reportClientError"
import { getAiImageModels, type AiImageModels } from "@/services/aiImages"

/** Models and prices shared by readers of the current account and provider settings. */
const modelsOnce = new Map<string, Promise<AiImageModels>>()
let modelsScope: string | null = null

/** For tests: forget the page's read. */
export function resetAiImageModelsCache(): void {
  modelsOnce.clear()
  modelsScope = null
}

/**
 * The image models: the chat composer's image mode, an offer card's
 * name and Options. Read while `enabled`; null until they arrive (or when the read
 * failed: the reader works without them and the next one asks again).
 */
export function useAiImageModels(enabled = true): AiImageModels | null {
  const user = useContext(AuthContext)?.user
  // Every provider flag is part of the key: turning any subscription on or off re-reads the models.
  const flags = Object.entries(user?.local_subscriptions ?? {}).filter(([, on]) => on === true).map(([key]) => key).sort().join(",")
  const signature = `${user?.id ?? "guest"}:${!!user?.local_ai_available}:${flags}`
  const [loaded, setLoaded] = useState<{ signature: string; models: AiImageModels } | null>(null)
  useEffect(() => {
    if (!enabled) return
    let live = true
    if (modelsScope !== signature) {
      modelsOnce.clear()
      modelsScope = signature
    }
    let request = modelsOnce.get(signature)
    if (!request) {
      request = getAiImageModels()
      modelsOnce.set(signature, request)
    }
    request.then((models) => { if (live) setLoaded({ signature, models }) }).catch((err: unknown) => {
      modelsOnce.delete(signature)
      reportClientError("load AI image models", err)
    })
    return () => { live = false }
  }, [enabled, signature])
  return loaded?.signature === signature ? loaded.models : null
}
