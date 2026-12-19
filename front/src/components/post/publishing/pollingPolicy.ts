import { ApiError } from "@/services/api";

export const POLL_INTERVAL = 2000;
// A single failed status poll is a blip and retries on the next tick. This
// many CONSECUTIVE failures (~10s) means the "Publishing…" toast is never going
// to resolve — the user is left guessing whether the post went out, and may
// publish again and duplicate it. Report once per streak (fires on the Nth
// failure only, and the counter resets on the first success) so a long outage
// stays one event per publish, not one every 2 seconds.
export const POLL_FAILURES_BEFORE_REPORT = 5;

// Failures that say nothing about our backend and must not be counted:
// the browser is offline (services/api.ts already lists this exact endpoint in
// BACKGROUND_ENDPOINT_PATTERNS, i.e. its network errors are known noise), or the
// session expired mid-publish — an expected 401 the chat poll skips for the same
// reason, and one that a batch restored from localStorage would replay on every
// page load. Not counted rather than reset, so a real outage streak survives a
// blip inside it.
export function isExpectedPollFailure(err: unknown): boolean {
  if (typeof navigator !== "undefined" && navigator.onLine === false) return true;
  return err instanceof ApiError && err.status === 401;
}

