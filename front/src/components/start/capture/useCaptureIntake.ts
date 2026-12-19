"use client";

import { useEffect, useRef } from "react";

import { START_PATH } from "@/components/studio/agentRoutes";
import { useAuth } from "@/hooks/useAuth";

import { CAPTURE_PARAM, readCaptureParam, stripCaptureParam } from "./captureFragment";
import { stashCapture } from "./captureStash";

/**
 * Takes a "Share to Postory" capture out of `/app`'s fragment once the app runs:
 * the extension may re-use an open /app tab (a hash change).
 * A load that arrives with one never gets here with it: the root layout's boot
 * script (captureStash) has already moved it to this tab's stash, before Next
 * and product analytics started; this is the same intake for a tab already running.
 *
 * The fragment goes with history.replaceState on a timeout, as useStartArrival
 * strips its query: Next patches replaceState in the app router's own effect.
 * Product analytics is long started by then, its initial URL clean; the URL scrubber
 * redacts the param from every event as the backstop.
 *
 * Not for a visitor already known to be signed out: the shell's redirect to
 * /login is then pending, and a replaceState to /app (Next syncs its router to
 * it) cancelled it — a blank /app. That redirect replaces the entry, fragment
 * and all.
 */
export function useCaptureIntake(pathname: string | null): void {
  const { isAuthenticated, isLoading } = useAuth();
  const signedOutRef = useRef(false);
  useEffect(() => {
    signedOutRef.current = !isLoading && !isAuthenticated;
  });
  useEffect(() => {
    if (pathname !== START_PATH) return;
    let strip: number | undefined;
    const intake = () => {
      const raw = readCaptureParam(window.location.hash);
      if (raw === null) return;
      stashCapture(raw);
      window.clearTimeout(strip);
      strip = window.setTimeout(() => {
        const { pathname: path, search, hash } = window.location;
        if (signedOutRef.current || !hash.includes(CAPTURE_PARAM)) return;
        window.history.replaceState(null, "", path + search + stripCaptureParam(hash));
      }, 0);
    };
    intake();
    window.addEventListener("hashchange", intake);
    return () => {
      window.removeEventListener("hashchange", intake);
      window.clearTimeout(strip);
    };
  }, [pathname]);
}
