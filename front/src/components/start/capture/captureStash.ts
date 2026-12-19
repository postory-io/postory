import { START_PATH } from "@/components/studio/agentRoutes";

import { CAPTURE_PARAM } from "./captureFragment";

/**
 * A capture between its arrival and the composer: the boot
 * script below takes it out of `/app`'s URL on the first load — before any
 * bundle runs, so before analytics starts and before a signed-out visitor is
 * sent to /login — and keeps it here, in this tab only. The start page takes it once the user is known: right away
 * when signed in, after sign-in otherwise. Taking it removes it, so a reload
 * or Back never seeds it again.
 */
const KEY = "postory.startCapture";

/** A capture not taken within this (a sign-in left for later) is dropped. */
const MAX_AGE_MS = 30 * 60 * 1000;

const EVENT = "postory:start-capture";

interface Stashed {
  raw: string;
  at: number;
}

/**
 * Inline in the root layout's <head> (BootScript): runs from the server HTML,
 * before Next's router and Analytics. `/app#postory-capture=…` moves to this
 * tab's stash and out of the URL. Product analytics' init stores `location.href` as the
 * person's `$initial_current_url` and sends it on every `/flags` call, where
 * `before_send` never runs: the capture went there whole. Here
 * the replaceState comes before Next patches history, so it neither cancels a
 * signed-out visitor's /login redirect nor leaves the router on the old URL.
 * Mirrors `readCaptureParam` / `stripCaptureParam` (captureStash.test.ts runs it).
 */
export const CAPTURE_BOOT_SCRIPT = `(function(){try{var l=window.location;if(l.pathname!==${JSON.stringify(
  START_PATH,
)})return;var k=${JSON.stringify(`${CAPTURE_PARAM}=`)},raw=null;var rest=l.hash.replace(/^#/,"").split("&").filter(function(p){if(p.indexOf(k)===0){if(raw===null){raw=p.slice(k.length);try{raw=decodeURIComponent(raw)}catch(e){}}return false}return p!==""&&p!==${JSON.stringify(
  CAPTURE_PARAM,
)}});if(raw===null)return;try{sessionStorage.setItem(${JSON.stringify(
  KEY,
)},JSON.stringify({raw:raw,at:Date.now()}))}catch(e){}history.replaceState(history.state,"",l.pathname+l.search+(rest.length?"#"+rest.join("&"):""))}catch(e){}})();`;

export function stashCapture(raw: string): void {
  try {
    window.sessionStorage.setItem(KEY, JSON.stringify({ raw, at: Date.now() } satisfies Stashed));
  } catch {
    // Storage off (private mode, quota): this arrival is not kept.
    return;
  }
  window.dispatchEvent(new Event(EVENT));
}

/** The stashed capture's raw value, once: reading it removes it. */
export function takeCapture(): string | null {
  try {
    const value = window.sessionStorage.getItem(KEY);
    if (value === null) return null;
    window.sessionStorage.removeItem(KEY);
    const stashed = JSON.parse(value) as Partial<Stashed>;
    if (typeof stashed.raw !== "string" || typeof stashed.at !== "number") return null;
    return Date.now() - stashed.at <= MAX_AGE_MS ? stashed.raw : null;
  } catch {
    return null;
  }
}

/** Called on each capture stashed after this tab's page mounted (the extension re-using an open tab). */
export function onCaptureStashed(listener: () => void): () => void {
  window.addEventListener(EVENT, listener);
  return () => window.removeEventListener(EVENT, listener);
}
