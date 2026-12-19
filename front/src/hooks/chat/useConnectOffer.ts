"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/hooks/useAuth";
import { setOnboardingFlag } from "@/services/onboarding";
import type { StudioSurface } from "@/types/studio";

/**
 * The one-time "connect your accounts" prompt at a turn's end, once the user has
 * created 3+ sessions. Posts surface only: setting the flag is what marks the
 * prompt as seen, and only the post studio renders `showConnectModal`. Firing it
 * on a surface that never shows the modal would burn the one-shot prompt.
 *
 * Never while the user is typing (the "lost input" class): a
 * modal opened over a composer with words in it takes the focus, and what they type
 * next goes nowhere. Then it waits for a later turn's end, still unseen.
 */
export function useConnectOffer(expectedSurface: StudioSurface) {
  const { user, refreshUser } = useAuth();
  const [showConnectModal, setShowConnectModal] = useState(false);
  const userRef = useRef(user);
  useEffect(() => { userRef.current = user; }, [user]);

  const offerConnect = useCallback(() => {
    const u = userRef.current;
    const sessionsCreated = Number(u?.onboarding_checklist?.sessions_created ?? 0);
    if (expectedSurface !== "posts" || u?.has_connectors || u?.onboarding_checklist?.connect_modal_shown) return;
    if (sessionsCreated < 3) return;
    if (typingNow()) return;
    setShowConnectModal(true);
    setOnboardingFlag("connect_modal_shown").then(() => refreshUser()).catch(() => {});
  }, [expectedSurface, refreshUser]);

  return { showConnectModal, setShowConnectModal, offerConnect };
}

/** The focus is in a text field with words in it: the user is writing a message. */
function typingNow(): boolean {
  if (typeof document === "undefined") return false;
  const el = document.activeElement;
  if (el instanceof HTMLTextAreaElement || el instanceof HTMLInputElement) return el.value.trim().length > 0;
  return el instanceof HTMLElement && el.isContentEditable && !!el.textContent?.trim();
}
