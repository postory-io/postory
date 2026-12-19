"use client";

import { useCallback, useId, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { XSignInStallPanel } from "@/components/auth/XSignInStallPanel";
import { XSignInReturnPanel } from "@/components/auth/XSignInReturnPanel";
import { useXSignInReturn, type XSignInReturn } from "@/components/auth/useXSignInReturn";
import { useRedirectStall, type RedirectStallInfo } from "@/hooks/useRedirectStall";
import { useResetOnPageRestore } from "@/hooks/useResetOnPageRestore";
import { launchesForm, submitAuthorizeForm } from "@/lib/oauthLaunch";
import { getXLoginAuthUrl } from "@/services/xAuth";
import { xSignInReadScopes } from "@/lib/xSignInScopes";
import { markFullPageNavigation } from "@/services/api";
import { clearSameTabLaunch, markSameTabLaunch } from "@/services/connectors";
import { useSafeNextPath } from "@/hooks/useSafeNextPath";
import { useCanAddAccount } from "@/hooks/useCanAddAccount";
import { readVisitorId } from "@/lib/ab/cookie";
import {
  clearAddAccountSnapshot,
  stashAddAccountSnapshot,
  stashXSignInContext,
} from "@/lib/addAccountRedirect";
import { toast } from "sonner";

interface XAuthButtonProps {
  /**
   * Which page renders it. Only `signup` opens the connect funnel: a returning
   * user's login onto an already-healthy connection sends no
   * `social_account_connected`, so a start fired there reads as a false stall.
   */
  mode: "login" | "signup";
  disabled?: boolean;
  /** Asked on click, before anything starts: true stops it here (an app's built-in browser, `useInAppSignIn`). */
  onHold?: () => boolean;
  /** Fires on click, before we navigate away. */
  onStart?: () => void;
  /**
   * The attempt ended with this page still here — it could not start, or the
   * navigation never left (X's app took it) — so the parent re-arms the Google
   * and email sign-in it disabled at `onStart`.
   */
  onAttemptEnd?: () => void;
}

/**
 * How long the launch may leave this page standing before it counts as never
 * having left; `useRedirectStall` floors it at 30 s (as ConnectStep's).
 */
const LAUNCH_STALL_MS = 10_000;

/**
 * "Continue with X" on /login and /register.
 *
 * Goes straight to X — no interstitial of our own. X's authorization screen
 * already itemises the scopes being granted, and `/welcome` explains what we do
 * with the data at the moment we start doing it, so a consent step in between
 * was a click for nothing. (The in-app connect drawer still shows the permission
 * list: there the user is granting access to an account, not signing in.)
 *
 * A full-page redirect rather than the popup the connect drawer uses: the
 * callback mints the session and then routes into the post-signup wizard, and a
 * popup would have to hand both across window boundaries for no benefit. The
 * cost is that add-account state cannot live in a React ref the way the Google
 * flow's does — see `lib/addAccountRedirect`.
 *
 * The hint under the button is always visible because the click redirects at
 * once, so nothing shown after it would be read. X's authorize page asks for
 * write scopes behind a "Sensitive permissions requested" box, and "Authorize
 * app" stays disabled until "I trust this app" is ticked; from 28 Sep 2026
 * cold visitors missed it and almost none came back to our callback.
 *
 * On Android the authorize page is reached by a GET form submit, which X's app
 * cannot claim (`lib/oauthLaunch`, its own kill switch). A launch that leaves
 * the page standing anyway is a stall: on Android it shows the app-opened panel
 * (Try again, the Open-by-default tip, Google/email below); elsewhere it only
 * clears the spinner. Either way `onAttemptEnd` re-arms the parent.
 *
 * A Back from X — the page did leave — is read by the same-tab marker
 * (`useXSignInReturn`): one `returned_without_result` stall
 * per attempt and the return panel (Try again, Sign in to X first, Google or
 * email below), whether the page comes back from the bfcache or loads fresh.
 */
export function XAuthButton({ mode, disabled, onHold, onStart, onAttemptEnd }: XAuthButtonProps) {
  const intl = useIntl();
  const [isLoading, setIsLoading] = useState(false);
  // The launch went out: the stall clock runs until the page leaves.
  const [launched, setLaunched] = useState(false);
  const [appOpened, setAppOpened] = useState(false);
  const [returned, setReturned] = useState<XSignInReturn | null>(null);
  const launchRef = useRef<"form" | "direct">("direct");
  const launchedRef = useRef(false);
  // The launch's same-tab marker landed in sessionStorage.
  const markerWrittenRef = useRef(false);
  const entryPoint = mode === "signup" ? "x_signup" : "x_login";
  const hintId = useId();
  const searchParams = useSearchParams();
  const nextPath = useSafeNextPath();
  // With no account in this browser this is a plain sign-in, so no snapshot is
  // stashed and the callback doesn't take the add-account path.
  const canAddAccount = useCanAddAccount();
  const isAddAccountMode =
    searchParams.get("addAccount") === "1" && canAddAccount;

  const endAttempt = useCallback(() => {
    launchedRef.current = false;
    setLaunched(false);
    setIsLoading(false);
    onAttemptEnd?.();
  }, [onAttemptEnd]);

  // Back from X: the marker reports it once and opens the return panel.
  const checkReturn = useXSignInReturn(setReturned);

  const handleStall = useCallback(
    (info: RedirectStallInfo) => {
      if (!launchedRef.current) return;
      // A Back from X (the page left) is a return, never the app taking it:
      // the marker reports it, as on every other Back. A marker written at
      // launch and gone now was consumed — by the callback (the sign-in
      // finished) or an earlier read — so nothing is
      // reported; only where it could never be written does the clock report.
      const neverLeft = info.reason === "timeout";
      if (neverLeft || (!checkReturn() && !markerWrittenRef.current)) {
        // Reported here; a later Back or reload must not report it again.
        clearSameTabLaunch();
        analytics.capture("oauth_connect_stalled", {
          platform: "x",
          entry_point: entryPoint,
          reason: neverLeft ? "navigation_never_left" : "returned_without_result",
          elapsed_ms: info.elapsedMs,
          launch: launchRef.current,
        });
      }
      if (neverLeft) setAppOpened(/android/i.test(window.navigator.userAgent));
      endAttempt();
    },
    [checkReturn, endAttempt, entryPoint],
  );

  useRedirectStall(launched, LAUNCH_STALL_MS, handleStall);

  // Back from X restores this page from the bfcache with the attempt still
  // armed: disarm it, or the clock reads the time spent on X as a stall.
  useResetOnPageRestore(
    useCallback(() => {
      if (launchedRef.current) endAttempt();
    }, [endAttempt]),
  );

  const handleClick = async () => {
    if (onHold?.()) return;
    setAppOpened(false);
    setReturned(null);
    // A new attempt: the last one's return can no longer be reported.
    clearSameTabLaunch();
    setIsLoading(true);
    onStart?.();
    try {
      // Adding a second Postory account: capture the browser's state now, while
      // we still can. The React-ref snapshot useAddAccountMode uses for the
      // Google popup cannot survive this redirect, so the callback picks this up
      // from sessionStorage and enforces the same cap.
      if (isAddAccountMode) stashAddAccountSnapshot();
      const ref = searchParams.get("ref");
      // For the callback's fallback sign-up when X refuses the account: the
      // backend's copy of these never reaches a refused callback.
      stashXSignInContext({ next: nextPath, ref });
      const { auth_url } = await getXLoginAuthUrl({
        next: nextPath,
        visitorId: readVisitorId(),
        ref,
        mode,
        // Read scopes only on /register: a returning user already accepted the
        // write scopes, and a read-only sign-in revokes their own channel grant
        // while storing no connection.
        ...(mode === "signup" && xSignInReadScopes() ? { scopes: "read" as const } : {}),
      });
      // "Continue with X" on /register connects the X account too (the backend
      // fires social_account_connected), so it opens the same funnel as every
      // other connect start — it used to fire nothing, and X showed more
      // connections than starts. Never on /login: see `mode`.
      const launch = launchesForm("x", window.navigator.userAgent) ? "form" : "direct";
      launchRef.current = launch;
      if (mode === "signup") {
        analytics.capture("oauth_connect_started", {
          platform: "x",
          entry_point: "x_signup",
          launch,
        });
      }
      // Every X sign-in callback drops it; one still here on a later visit
      // to this page is a Back from X (`useXSignInReturn`).
      markerWrittenRef.current = markSameTabLaunch("x", launch, entryPoint);
      if (launch === "form") {
        submitAuthorizeForm(auth_url);
      } else {
        // Flag the navigation so requests Safari kills mid-redirect aren't
        // reported as errors.
        markFullPageNavigation();
        window.location.assign(auth_url);
      }
      launchedRef.current = true;
      setLaunched(true);
    } catch (err) {
      clearAddAccountSnapshot();
      clearSameTabLaunch();
      console.error("Failed to start X sign-in:", err);
      toast.error(
        intl.formatMessage({ id: "auth.x_start_failed", defaultMessage: "Couldn't start sign-in with X. Please try again." }),
      );
      endAttempt();
    }
  };

  return (
    <div className="space-y-1.5">
      <Button
        type="button"
        variant="outline"
        className="h-12 w-full gap-3 border-line2 bg-background text-[12.5px] hover:border-spot-text hover:bg-transparent hover:text-spot-text"
        disabled={disabled || isLoading}
        onClick={handleClick}
        aria-describedby={hintId}
        data-testid="x-auth-button"
      >
        {isLoading ? (
          <Loader2 className="size-5 animate-spin" />
        ) : (
          /* eslint-disable-next-line @next/next/no-img-element */
          <img src="/icons/x.svg" alt="" className="size-5 dark:invert" />
        )}
        {intl.formatMessage({ id: "auth.continue_with_x", defaultMessage: "Continue with X" })}
      </Button>
      <p
        id={hintId}
        className="text-center text-xs leading-5 text-faint"
        data-testid="x-auth-trust-hint"
      >
        {intl.formatMessage({ id: "auth.x_trust_hint", defaultMessage: "On X, tick “I trust this app” to enable Authorize." })}
      </p>
      {returned && !appOpened && (
        <XSignInReturnPanel
          mode={mode}
          entryPoint={returned.entryPoint}
          launch={returned.launch}
          onTryAgain={() => void handleClick()}
        />
      )}
      {appOpened && (
        <XSignInStallPanel
          mode={mode}
          entryPoint={entryPoint}
          onTryAgain={() => void handleClick()}
        />
      )}
    </div>
  );
}
