"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { useIntl } from "react-intl";
import { useConnectionAppeared } from "@/hooks/useConnectionAppeared";
import { useResetOnPageRestore } from "@/hooks/useResetOnPageRestore";
import { useRedirectStall, type RedirectStallInfo } from "@/hooks/useRedirectStall";
import { setOAuthConnectWay, setOAuthEntryPoint } from "@/services/connectors";
import { isBrowserHandoffPlatform } from "@/services/auth";
import { refusalText } from "@/lib/apiErrorText";
import { ApiError } from "@/services/api";
import { toast } from "sonner";
import analytics from "@/lib/analytics";
import { useRouter } from "next/navigation";
import {
  CONNECT_TOASTS,
  PLATFORM_CONNECT_CONFIG,
  type ConnectKey,
} from "@/components/connectors/platformConnectConfig";
import { connectKeyPlatform } from "@/lib/connectablePlatforms";
import {
  SAME_TAB_STALL_MS,
  launchesInSameTab,
  navigateSameTab,
  openAuthPopup,
  sameTabTarget,
  type ConnectLaunch,
} from "@/components/connectors/connectLaunch";
import { connectedSinceLaunch } from "@/components/connectors/connectedSinceLaunch";
import { useAuthUrlPrefetch } from "@/components/connectors/useAuthUrlPrefetch";
import { answersInFlight, useConnectAnswer } from "@/components/connectors/useConnectAnswer";
import { detectInAppBrowser, type InAppBrowserInfo } from "@/lib/inAppBrowser";
import { clearOAuthPopupMarker } from "@/lib/oauthConnectChannel";
import { appClaimsAuthorizePage } from "@/lib/oauthLaunch";
import type { ConnectorResponse } from "@/types/connector";

/**
 * How long an authorization may run with no callback before we stop pretending
 * it is still going and offer a way out.
 *
 * The failure this guards has no end at all: a paying user
 * started the X flow six times, spent 40–100s in the provider tab each time and
 * never came back — the provider had eaten the `authorize` params behind its
 * own sign-in wall, and our side saw zero errors.
 *
 * 90s, not the 25s this shipped with: that deadline was tuned against a stall
 * signal that was itself wrong (`popup.closed`, see below) and fired over people
 * reading a consent screen — 32 of 34 `oauth_connect_abandoned` came
 * `from_phase="stalled"`.
 */
const STALL_AFTER_MS = 90_000;

/**
 * The other stall signal, and the better one: the user came back to THIS tab
 * with nothing. Earlier than the clock, but not in the first seconds, where a
 * stray focus event is not a giving-up.
 */
const STALL_ON_RETURN_AFTER_MS = 20_000;

export type ConnectPhase = "idle" | "connecting" | "stalled" | "handoff";

/** The in-app browser to hand off from — only where the secure handoff carries the network. */
function handoffBrowser(network: string): InAppBrowserInfo | null {
  return isBrowserHandoffPlatform(network) ? detectInAppBrowser() : null;
}

export interface UsePlatformConnectOptions {
  /** The tile connected: Instagram's two ways are one network, two keys. */
  platform: ConnectKey;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConnected?: (connection: ConnectorResponse) => void;
  entryPoint?: string;
  /** The handle field's start (a reconnect's account, `reconnectHandle`). */
  initialHandle?: string;
}

/**
 * The connect drawer's controller: one OAuth attempt from the tap to its
 * answer — the launch (popup, or same tab on Android: X's form submit, the
 * Chrome intent), both callback channels, a connect that finished in another tab, the
 * stall watchdog and the telemetry. `PlatformConnectModal` renders the rest.
 */
export function usePlatformConnect({
  platform,
  open,
  onOpenChange,
  onConnected,
  entryPoint,
  initialHandle,
}: UsePlatformConnectOptions) {
  const config = PLATFORM_CONNECT_CONFIG[platform];
  // The network this tile connects (a connection's `platform`).
  const network = connectKeyPlatform(platform);
  const [phase, setPhase] = useState<ConnectPhase>("idle");
  const [browserInfo, setBrowserInfo] = useState<InAppBrowserInfo | null>(null);
  // Optional OAuth login_hint (e.g. Bluesky custom-domain / self-hosted handle).
  // Only surfaced when the platform config declares a `handleField`.
  const [handle, setHandle] = useState(config.handleField ? initialHandle ?? "" : "");
  const intl = useIntl();
  const router = useRouter();
  const startedAtRef = useRef<number | null>(null);
  const attemptRef = useRef(0);
  // State twin of `attemptRef`: keys the other-tab poll, so a retry re-arms it.
  const [attemptId, setAttemptId] = useState(0);
  // And of `startedAtRef`: what that poll calls new.
  const [launchedAt, setLaunchedAt] = useState(0);
  // This attempt navigates the tab itself (the Chrome intent) — its stall clock.
  const [sameTab, setSameTab] = useState(false);
  const launchRef = useRef<ConnectLaunch | null>(null);
  // The attempt's authorize URL, unspent until its callback lands: the
  // app-opened stall panel offers it again. Dropped when its state expires.
  const authUrlRef = useRef<string | null>(null);
  const [appOpenedUrl, setAppOpenedUrl] = useState<string | null>(null);
  // The provider answered (success, denial or error) — the attempt is settled,
  // so a deadline that lapses while the exchange is in flight is not a stall.
  const settledRef = useRef(false);
  // The answer can arrive on two channels now; the `code` is single-use, so a
  // second delivery of the same one must be dropped, not exchanged again.
  const handledRef = useRef(new Set<string>());
  // Binds a broadcast callback to this modal's attempt — the channel is
  // origin-wide, so without it another tab could answer for us.
  const nonceRef = useRef<string | null>(null);
  // Read by callbacks that must not act on a stale render's phase.
  const phaseRef = useRef<ConnectPhase>("idle");

  const isLoading = phase === "connecting";

  const goPhase = useCallback((next: ConnectPhase) => {
    phaseRef.current = next;
    setPhase(next);
  }, []);

  /**
   * One event family for the whole authorization, so the drop-off is a funnel
   * in product analytics instead of an archaeology dig through nginx and autocapture.
   */
  const track = useCallback(
    (event: string, extra?: Record<string, unknown>) => {
      analytics.capture(event, {
        platform: network,
        ...(network !== platform ? { connect_way: platform } : {}),
        entry_point: entryPoint,
        attempt: attemptRef.current,
        elapsed_ms: startedAtRef.current ? Date.now() - startedAtRef.current : undefined,
        launch: launchRef.current ?? undefined,
        ...extra,
      });
    },
    [network, platform, entryPoint],
  );

  // Held only while the drawer is open on a browser that launches in the same
  // tab: that tap must navigate synchronously to keep its gesture. Everywhere
  // else the popup path fetches on tap, as it always did.
  const {
    prefetch: prefetchAuthUrl,
    take: takeAuthUrl,
    acquire: acquireAuthUrl,
    reset: resetAuthUrls,
  } = useAuthUrlPrefetch(open && launchesInSameTab(platform) ? [platform] : []);

  // The popup-blocked fallback and the same-tab launch navigate this document
  // away, so Back can restore it mid-flight with the Connect button dead. Safe
  // for the popup path too: `pageshow` cannot fire while the opener stays put.
  // A restored page may be back from a flow that spent the held URL's state.
  // A stall already recorded for this attempt stays: Back from a same-tab launch
  // wakes the stall clock (visibilitychange) before this pageshow, and its help
  // and fresh retry URL are what the user came back to.
  useResetOnPageRestore(
    useCallback(() => {
      if (phaseRef.current === "stalled") return;
      goPhase("idle");
      resetAuthUrls();
    }, [goPhase, resetAuthUrls]),
  );

  // Reset the handle when the modal closes so a stale hint can't leak into the
  // next open (or a platform switch on the same modal instance). Adjusted while
  // rendering, not in an effect (react-hooks/set-state-in-effect).
  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (!open) setHandle("");
  }

  // A stalled attempt is the whole point of this component's recovery path, but
  // it must not survive into the next time the modal is opened.
  useEffect(() => {
    if (open && phaseRef.current === "stalled") goPhase("idle");
  }, [open, goPhase]);

  // The connect finished in another tab or document (the provider's app handed
  // back to a new tab, a pasted link, a popup that spent the code itself): this
  // drawer never hears the callback, so it watches for the account instead.
  const handleAppeared = useCallback(
    (connection: ConnectorResponse) => {
      // Our own exchange (or the popup's `done`) owns this attempt.
      if (settledRef.current) return;
      if (phaseRef.current !== "connecting" && phaseRef.current !== "stalled") return;
      settledRef.current = true;
      nonceRef.current = null;
      clearOAuthPopupMarker(config.messageType);
      track("oauth_connect_completed", { finished_in: "other_tab" });
      goPhase("idle");
      onOpenChange(false);
      if (onConnected) onConnected(connection);
      else router.replace("/settings/channels");
    },
    [config.messageType, goPhase, onConnected, onOpenChange, router, track],
  );

  // Opening the provider backgrounds this tab, and a backgrounded mobile tab
  // runs no timers — so a bare `setTimeout` could sleep through the whole stall
  // and the recovery panel never appear. `useRedirectStall` re-checks the clock
  // on every wake instead.
  const onStalled = useCallback(
    (info: RedirectStallInfo) => {
      // The deadline caught our own exchange, not a dead handoff.
      if (settledRef.current) return;
      setBrowserInfo(handoffBrowser(network));
      // Android, a provider app that claims its authorize page, a page that never left (a
      // wake after pagehide is a Back): the app took it: the app-opened panel (URL kept).
      const liveUrl = authUrlRef.current;
      const neverLeft = !info.left;
      setAppOpenedUrl(
        neverLeft && liveUrl && appClaimsAuthorizePage(network) && /android/i.test(navigator.userAgent)
          ? liveUrl
          : null,
      );
      goPhase("stalled");
      // The page stayed, so a retry is possible: hold a URL for its tap.
      if (launchesInSameTab(platform)) prefetchAuthUrl(platform);
      // A frozen tab wakes into this clock before it hears that another tab
      // finished the connect (the popup's queued `done`): read the
      // connection first, and report only a stall nothing had answered.
      const attempt = attemptRef.current;
      const launch = launchRef.current ?? undefined;
      const startedAt = startedAtRef.current ?? Date.now() - info.elapsedMs;
      void connectedSinceLaunch(network, startedAt).then((connection) => {
        const current = attemptRef.current === attempt;
        if (connection && current) handleAppeared(connection);
        if (connection || (current && settledRef.current)) return;
        track("oauth_connect_stalled", { reason: info.reason, attempt, launch, elapsed_ms: info.elapsedMs });
      });
    },
    [goPhase, handleAppeared, network, platform, prefetchAuthUrl, track],
  );

  useRedirectStall(
    phase === "connecting",
    sameTab ? SAME_TAB_STALL_MS : STALL_AFTER_MS,
    onStalled,
    STALL_ON_RETURN_AFTER_MS,
  );

  // Past the state's lifetime the attempt's URL is dead (a 400 at the
  // callback): the stall panel falls back to its default recovery.
  const handleExpired = useCallback(() => {
    authUrlRef.current = null;
    setAppOpenedUrl(null);
  }, []);

  useConnectionAppeared(
    phase === "connecting" || phase === "stalled" ? network : null,
    attemptId,
    launchedAt,
    handleAppeared,
    handleExpired,
  );

  useConnectAnswer({
    config,
    network,
    entryPoint,
    onConnected,
    onOpenChange,
    goPhase,
    track,
    refs: { settledRef, handledRef, nonceRef, phaseRef, launchRef },
  });

  const handleConnect = async (skipBrowserCheck = false) => {
    const detected = skipBrowserCheck ? null : handoffBrowser(network);
    if (detected) {
      setBrowserInfo(detected);
      goPhase("handoff");
      track("oauth_browser_handoff_shown", {
        detected_app: detected.app,
        detected_os: detected.os,
        reason: "detected_before_oauth",
      });
      return;
    }

    attemptRef.current += 1;
    setAttemptId(attemptRef.current);
    const startedAt = Date.now();
    startedAtRef.current = startedAt;
    setLaunchedAt(startedAt);
    settledRef.current = false;
    // A retry gets a fresh authorization, so the previous attempt's answers are
    // no longer duplicates to guard against — nor may they still be claimed.
    handledRef.current.clear();
    nonceRef.current = null;
    launchRef.current = null;
    authUrlRef.current = null;
    setAppOpenedUrl(null);
    const inSameTab = launchesInSameTab(platform);
    setSameTab(inSameTab);
    goPhase("connecting");
    answersInFlight.delete(config.messageType);
    // A same-tab launch leaves this page: the callback returns to it.
    const here = window.location;
    setOAuthEntryPoint(entryPoint, inSameTab ? here.pathname + here.search : undefined);
    // The tile, for a callback page that offers the same way again (Meta's).
    setOAuthConnectWay(platform);
    // Android: X through the form submit, or X/Threads through the Chrome
    // intent — this tab, from the tap, synchronously when a URL is held.
    // No popup marker: the callback lands in this tab (or, when the app took
    // the page, in another one, which the poll above notices).
    const launchHere = (authUrl: string, prefetched: boolean) => {
      const plan = sameTabTarget(authUrl, platform);
      authUrlRef.current = authUrl;
      launchRef.current = plan.launch;
      clearOAuthPopupMarker(config.messageType);
      track("oauth_connect_started", { popup_blocked: false, same_tab: true, prefetched });
      navigateSameTab(plan);
    };
    try {
      if (inSameTab) {
        const ready = takeAuthUrl(platform);
        if (ready) launchHere(ready, true);
        else launchHere(await acquireAuthUrl(platform), false);
        return;
      }
      const { auth_url } = await config.getAuthUrl(
        config.handleField ? { handle } : undefined,
      );
      authUrlRef.current = auth_url;
      const opened = openAuthPopup(auth_url, config, intl);
      if (opened) {
        nonceRef.current = opened.nonce;
        launchRef.current = "popup";
        track("oauth_connect_started", { popup_blocked: false });
      } else {
        // Popup blocked — fall back to direct navigation.
        launchRef.current = "direct";
        setOAuthEntryPoint(entryPoint, here.pathname + here.search);
        clearOAuthPopupMarker(config.messageType);
        track("oauth_connect_started", { popup_blocked: true });
        window.location.href = auth_url;
      }
    } catch (err) {
      // A 4xx here is the server telling the user what to fix — a mistyped
      // Bluesky handle, most of it. Same split as `handleOAuthMessage`: show
      // that message instead of a generic one, and don't report a typo as a
      // production error.
      const expected = err instanceof ApiError && err.status < 500;
      if (!expected) console.error("Failed to get auth URL:", err);
      track("oauth_connect_failed", {
        reason: "auth_url_error",
        status: err instanceof ApiError ? err.status : undefined,
      });
      // A 503 `<network>_not_configured` (`meta_not_configured`, `pinterest_not_configured`):
      // the server has no app keys for it — its own line.
      const notSetUp = err instanceof ApiError && err.status === 503 && Boolean(err.code?.endsWith("_not_configured"));
      const startFailed = intl.formatMessage(CONNECT_TOASTS.startFailed);
      toast.error(
        notSetUp
          ? intl.formatMessage(CONNECT_TOASTS.notConfigured)
          : expected
            ? refusalText(err, intl, err.detail, startFailed)
            : startFailed,
      );
      goPhase("idle");
    }
  };

  const openProviderLogin = () => {
    track("oauth_connect_recovery", { action: "provider_login" });
    window.open(config.loginUrl, "_blank", "noopener,noreferrer");
  };

  const handleOpenChange = (next: boolean) => {
    if (!next && phaseRef.current !== "idle") {
      // Nobody is listening any more — a late callback should finish the
      // connect in its own tab rather than wait for a claim that never comes.
      clearOAuthPopupMarker(config.messageType);
      if (phaseRef.current === "handoff" || phaseRef.current === "stalled") {
        track("oauth_browser_handoff_abandoned", { from_phase: phaseRef.current });
      }
      track("oauth_connect_abandoned", { from_phase: phaseRef.current });
      goPhase("idle");
    }
    onOpenChange(next);
  };

  return {
    config,
    phase,
    isLoading,
    browserInfo,
    handle,
    setHandle,
    handleConnect,
    openProviderLogin,
    handleOpenChange,
    appOpenedUrl,
  };
}
