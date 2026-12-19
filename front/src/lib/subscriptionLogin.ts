"use client"

import { useSyncExternalStore } from "react"

/**
 * Which local subscription is being signed in. Any "Connect account" / "Reconnect account" control opens it; the one dialog
 * (`components/localAi/SubscriptionLoginHost`, mounted in the root layout) shows it, so a menu that closes on the
 * click does not take the dialog with it. `accountChanges` counts the finished sign-ins and logouts, for a screen that
 * re-reads then.
 */
let target: string | null = null
let accountChanges = 0
let signInBegun = false
const listeners = new Set<() => void>()

function emit() {
  listeners.forEach((listener) => listener())
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function openSubscriptionLogin(provider: string) {
  target = provider
  signInBegun = false
  emit()
}

export function closeSubscriptionLogin() {
  target = null
  signInBegun = false
  emit()
}

/**
 * True once per opening: a dialog that mounts again (a hot reload while the app is being edited) reads the sign-in under
 * way instead of starting another, which would change the code the person has just copied.
 */
export function claimSignInStart(): boolean {
  if (signInBegun) return false
  signInBegun = true
  return true
}

export function noteSubscriptionAccountChanged() {
  accountChanges += 1
  emit()
}

export function useSubscriptionLoginTarget(): string | null {
  return useSyncExternalStore(subscribe, () => target, () => null)
}

export function useSubscriptionAccountChanges(): number {
  return useSyncExternalStore(subscribe, () => accountChanges, () => 0)
}
