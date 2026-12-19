"use client"

import { useContext, useMemo } from "react"

import { AuthContext } from "@/contexts/AuthContext"
import { localAiProviders, providerName, subscriptionProviderOf } from "@/lib/localAi"

/** The current user's providers and a name lookup for a provider key. Works outside an AuthProvider: empty then. */
export function useLocalAiProviders() {
  const user = useContext(AuthContext)?.user
  const providers = useMemo(() => localAiProviders(user), [user])
  return useMemo(() => ({ providers, nameOf: (provider: string) => providerName(provider, providers) }), [providers])
}

/** The provider name of a subscription model id (a picture's model), else null. */
export function useSubscriptionNameOf(): (id: string | null | undefined) => string | null {
  const { nameOf } = useLocalAiProviders()
  return useMemo(() => (id) => {
    const provider = subscriptionProviderOf(id)
    return provider ? nameOf(provider) : null
  }, [nameOf])
}
