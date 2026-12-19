"use client";

import { useSidePanelState } from "@/components/layout/side-panel/useSidePanelState";

export { CLOSE_DELAY_MS, OPEN_DELAY_MS } from "@/components/layout/side-panel/useSidePanelState";

/** "1" while the panel is pinned open; absent otherwise. */
export const PINNED_KEY = "postory-chat-panel-pinned";
/** The old Studio rail's collapse flag: its meaning does not carry over, so it is dropped on first read. */
export const OLD_COLLAPSED_KEY = "postory-studio-rail-collapsed";

/** The chat panel's open state: the shared side panel's, collapsed by default (`useSidePanelState`). */
export function useChatPanelState() {
  return useSidePanelState(PINNED_KEY, { legacyKey: OLD_COLLAPSED_KEY });
}
