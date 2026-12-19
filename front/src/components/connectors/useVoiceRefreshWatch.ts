"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { getAccountSettings } from "@/services/connectors";
import type { AccountSettingsResponse } from "@/types/connector";

const POLL_MS = 3000;
/** The run's own model call is capped at 2 minutes; stop asking well after it. */
const MAX_POLLS = 60;

/** The fields a finished "Refresh writing profile" run changes. */
const VOICE_FIELDS = [
  "voice_profile",
  "voice_profile_text",
  "voice_refreshed_at",
  "voice_refresh_active",
] as const satisfies readonly (keyof AccountSettingsResponse)[];

/**
 * Follows a paid "Refresh writing profile" run by re-reading the account settings until
 * `voice_refresh_active` clears, then writes the new profile into the page's
 * settings and reports whether a profile was built (`voice_refreshed_at` moved).
 * A page opened while a run is live follows it too.
 */
export function useVoiceRefreshWatch(
  connectionId: string,
  settings: AccountSettingsResponse,
  setSettings: React.Dispatch<React.SetStateAction<AccountSettingsResponse | null>>,
  onDone: (built: boolean) => void,
) {
  const [started, setStarted] = useState(false);
  const running = started || settings.voice_refresh_active;
  const baseline = useRef(settings.voice_refreshed_at);
  const done = useRef(onDone);
  useEffect(() => {
    done.current = onDone;
  }, [onDone]);

  useEffect(() => {
    if (!running) return;
    let polls = 0;
    let stopped = false;
    const timer = window.setInterval(() => {
      polls += 1;
      getAccountSettings(connectionId)
        .then((fresh) => {
          if (stopped || (fresh.voice_refresh_active && polls < MAX_POLLS)) return;
          stopped = true;
          window.clearInterval(timer);
          setSettings((prev) => {
            if (!prev) return prev;
            const next = { ...prev };
            for (const key of VOICE_FIELDS) (next as Record<string, unknown>)[key] = fresh[key];
            return next;
          });
          setStarted(false);
          done.current(fresh.voice_refreshed_at !== baseline.current);
          baseline.current = fresh.voice_refreshed_at;
        })
        .catch((err) => console.error("Failed to follow the writing profile refresh:", err));
    }, POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [connectionId, running, setSettings]);

  const start = useCallback(() => {
    baseline.current = settings.voice_refreshed_at;
    setStarted(true);
  }, [settings.voice_refreshed_at]);

  return { running, start };
}
