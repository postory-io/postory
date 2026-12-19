"use client";

import { useCallback, useEffect } from "react";
import { useRouter } from "next/navigation";
import { usePathname } from "@/lib/i18n/usePathname";

import { START_PATH } from "@/components/studio/agentRoutes";

/**
 * An attention row that asks the agent for something ("5 comments
 * without a reply · Reply"): its request goes in the Home composer with that
 * channel picked, focused, never sent — the user sends it, edits it or drops it
 * (one click used to start a paid chat). The row lives in the top
 * bar on every page: off Home the request waits in this tab (sessionStorage) for
 * Home to take it on arrival; on Home it is taken at once.
 */
const KEY = "postory.attentionFill";
const EVENT = "postory:attention-fill";

export interface AttentionFill {
  message: string;
  connectionId: string;
}

function takeAttentionFill(): AttentionFill | null {
  try {
    const raw = window.sessionStorage.getItem(KEY);
    window.sessionStorage.removeItem(KEY);
    const fill = raw ? (JSON.parse(raw) as Partial<AttentionFill>) : null;
    return fill?.message && fill.connectionId ? { message: fill.message, connectionId: fill.connectionId } : null;
  } catch {
    return null;
  }
}

/** The row's Reply: its request into the Home composer (Home opened first when elsewhere). */
export function useAttentionChat() {
  const router = useRouter();
  const pathname = usePathname();
  return useCallback((message: string, connectionId: string) => {
    try {
      window.sessionStorage.setItem(KEY, JSON.stringify({ message, connectionId }));
    } catch {
      return;
    }
    if (pathname === START_PATH) window.dispatchEvent(new Event(EVENT));
    else router.push(START_PATH);
  }, [router, pathname]);
}

/** Home's side: a waiting request (on arrival, or a Reply while here) picks its channel and fills the composer. */
export function useAttentionFillListener(apply: (fill: AttentionFill) => void) {
  useEffect(() => {
    const take = () => {
      const fill = takeAttentionFill();
      if (fill) apply(fill);
    };
    take();
    window.addEventListener(EVENT, take);
    return () => window.removeEventListener(EVENT, take);
  }, [apply]);
}
