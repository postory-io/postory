"use client";

import { useEffect } from "react";

import { AttentionStrip } from "@/components/start/attention/AttentionStrip";
import { useAttention } from "@/components/start/attention/useAttention";
import { useAuth } from "@/hooks/useAuth";

/**
 * The bar's notices slot: what needs the user (an account to reconnect, an
 * email to verify, failed posts…), as one warning chip at the bar's start that
 * lists them all. The frame mounts it once for every bar, so it reads once per
 * shell and again when the tab regains focus. A new kind of notice is a row in
 * `attentionItems` (and, from the backend, a key in `/api/home/attention`).
 * `onReady` hears when the first read has answered (the frame holds the bar's
 * right-hand group until then, so the chip never pushes Setup and the bell).
 */
export function TopBarNotices({ onReady }: { onReady?: (ready: boolean) => void } = {}) {
  const { refreshUser } = useAuth();
  const attention = useAttention();
  useEffect(() => {
    onReady?.(attention.ready);
  }, [attention.ready, onReady]);
  return (
    <AttentionStrip
      attention={attention}
      onConnected={() => {
        attention.refresh();
        void refreshUser().catch(() => {});
      }}
    />
  );
}
