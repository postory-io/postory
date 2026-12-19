"use client";

import { useCallback } from "react";
import { useRouter } from "next/navigation";

import { channelsReturnPath } from "@/lib/slotReturn";

/**
 * "Open the account-slot purchase" as a request, not a navigation.
 *
 * Every buy-a-slot CTA used to be a `<Link href="/accounts?buy-slot=1">`, and the
 * accounts page consumed that query ONCE on mount. That silently broke the most
 * common case: the suspended-account card lives ON /accounts, so clicking it is a
 * same-route navigation — the page never remounts, the mount-time effect never
 * re-runs, and nothing at all happens.
 *
 * So the accounts page registers a handler while it is mounted and CTAs ask for
 * the dialog directly; only callers on some other route fall back to the URL
 * handoff, which still works because that really is a fresh mount.
 *
 * Deliberately a module-level singleton rather than context: `LimitReachedDialog`
 * renders from the global billing provider, above every page, so no provider the
 * accounts page owns could reach it. Mirrors `setLimitErrorHandler` in
 * `services/api`.
 */
type AccountSlotHandler = (platform?: string | null) => void;

let handler: AccountSlotHandler | null = null;

/** Registered by the accounts page for as long as it is mounted. */
export function setAccountSlotHandler(next: AccountSlotHandler | null): void {
  handler = next;
}

/**
 * Ask the mounted accounts page to open the slot dialog.
 *
 * @param platform Connect a NEW account of this network right after the slot
 *   lands — only for a blocked connect attempt. Omit for a bare slot: a paused
 *   or read-only account's reactivation is one (a network there opens "Add
 *   another account" and keeps the dialog open after the buy).
 * @returns false when no accounts page is mounted — the caller should navigate.
 */
export function requestAccountSlot(platform?: string | null): boolean {
  if (!handler) return false;
  handler(platform ?? null);
  return true;
}

/**
 * Buy-a-slot click handler: opens the dialog in place when we're already on the
 * accounts page, otherwise routes there with the handoff query — a connect's
 * network in it (`?buy-slot=x`), so the connect still follows the buy; a
 * reactivation passes none (`?buy-slot=1`).
 */
export function useBuyAccountSlot(): (platform?: string | null) => void {
  const router = useRouter();
  return useCallback(
    (platform?: string | null) => {
      if (requestAccountSlot(platform)) return;
      router.push(channelsReturnPath(platform ?? null));
    },
    [router],
  );
}
