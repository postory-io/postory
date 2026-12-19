"use client";

import { useEffect, useRef } from "react";

/** One channel for every chat of this browser; a message names its session. */
export const CHAT_TURN_CHANNEL = "postory-chat-turns";
/** Coming back fires both `visibilitychange` and `focus`: one re-read for the pair. */
const RESYNC_GAP_MS = 1000;

export type ChatTurnSignal = { sessionId: string; turn: "started" | "ended" };

/**
 * A chat open in two tabs, or left in a background one, never shows stale posts:
 * - a tab that comes back into view or focus re-reads its chat;
 * - a turn one tab of this browser starts or ends is told to the chat's other tabs,
 *   which re-read it (and so follow a started run live).
 * `resync` decides what to read and skips while its own turn runs; `running` is this
 * tab's turn (its task id set), whose edges it tells the others. No socket: the
 * session GET and the task status the reconnect on load already reads.
 */
export function useChatResync(sessionId: string, running: boolean, resync: () => void): void {
  const resyncRef = useRef(resync);
  useEffect(() => { resyncRef.current = resync; }, [resync]);
  const channelRef = useRef<BroadcastChannel | null>(null);

  useEffect(() => {
    if (!sessionId) return;
    let last = 0;
    const onReturn = () => {
      if (document.visibilityState !== "visible") return;
      const now = Date.now();
      if (now - last < RESYNC_GAP_MS) return;
      last = now;
      resyncRef.current();
    };
    document.addEventListener("visibilitychange", onReturn);
    window.addEventListener("focus", onReturn);

    const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(CHAT_TURN_CHANNEL);
    channelRef.current = channel;
    if (channel) {
      channel.onmessage = (event: MessageEvent<ChatTurnSignal>) => {
        if (event.data?.sessionId === sessionId) resyncRef.current();
      };
    }
    return () => {
      document.removeEventListener("visibilitychange", onReturn);
      window.removeEventListener("focus", onReturn);
      channel?.close();
      channelRef.current = null;
    };
  }, [sessionId]);

  const wasRunning = useRef(false);
  useEffect(() => {
    if (running === wasRunning.current) return;
    wasRunning.current = running;
    const signal: ChatTurnSignal = { sessionId, turn: running ? "started" : "ended" };
    channelRef.current?.postMessage(signal);
  }, [running, sessionId]);
}
