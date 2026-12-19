"use client"

import { SubscriptionLoginDialog } from "@/components/providers/lazyRootDialogs"
import { closeSubscriptionLogin, useSubscriptionLoginTarget } from "@/lib/subscriptionLogin"

/** The one place the subscription sign-in dialog mounts: nothing until a "Log in" control opens it. */
export function SubscriptionLoginHost() {
  const provider = useSubscriptionLoginTarget()
  return provider ? <SubscriptionLoginDialog key={provider} provider={provider} onClose={closeSubscriptionLogin} /> : null
}
