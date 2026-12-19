"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { captureWhenReady } from "@/lib/analyticsReady";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { FormInput } from "@/components/auth/FormInput";
import { XSuspendedSignup } from "@/components/auth/XSuspendedSignup";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { ApiError, getAuthToken, markFullPageNavigation } from "@/services/api";
import { reportClientError } from "@/lib/reportClientError";
import { isXLoginCodeSpent, markXLoginCodeSpent } from "@/lib/xLoginSpentCode";
import { completeXLogin, completeXSignup } from "@/services/xAuth";
import { clearSameTabLaunch } from "@/services/connectors";
import {
  clearAddAccountSnapshot,
  consumeAddAccountSnapshot,
  consumeXSignInContext,
  hasAddAccountSnapshot,
  rollbackAddAccount,
  storeAddedAccount,
  type XSignInContext,
} from "@/lib/addAccountRedirect";
import { safeNextPath } from "@/hooks/useSafeNextPath";
import {
  X_CONNECTED_ELSEWHERE,
  connectedElsewhereLoginPath,
  parseSignInHint,
} from "@/lib/signInHint";
import { refusalText } from "@/lib/apiErrorText";
import { accountCapText } from "@/components/auth/authErrorMessage";
import { exceedsAccountCap } from "@/services/storedAccounts";
import type { XLoginResponse } from "@/types/auth";
import { StatusFrame } from "@/components/auth/StatusFrame";

type Phase = "exchanging" | "email_required" | "error";

/** The backend's code for "X refused: this account is suspended" (sign-in only). */
const X_ACCOUNT_SUSPENDED = "x_account_suspended";

/** The sign-in at work; also what the server sends (the page's Suspense fallback). */
function SigningIn() {
  const intl = useIntl();
  return (
    <div className="pa-status-box flex flex-col items-center gap-4">
      <Loader2 className="size-8 animate-spin text-spot-text" />
      <p
        className="text-sm text-muted-foreground"
        data-testid="x-login-status"
        data-state="loading"
      >
        {intl.formatMessage({ id: "auth.callback.signing_in", defaultMessage: "Signing you in with {provider}..." }, { provider: "X" })}
      </p>
    </div>
  );
}

/**
 * Landing page for the X OAuth redirect (`/auth/x/callback`).
 *
 * Public on purpose — this is the page that *creates* the session, so it must
 * work with no token in hand. It reads an existing token only to route a
 * reload of a code this tab already spent.
 */
function XCallbackInner() {
  const intl = useIntl();
  const searchParams = useSearchParams();
  const router = useRouter();
  const [phase, setPhase] = useState<Phase>("exchanging");
  const [pending, setPending] = useState<XLoginResponse | null>(null);
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [emailTaken, setEmailTaken] = useState(false);
  // Over the add-account cap: the sign-in itself worked, we just refused to
  // keep one more session — so the exit is back to the app, not back to login.
  const [capExceeded, setCapExceeded] = useState(false);
  // X refused a suspended account: offer Google/email sign-up, not a dead end.
  const [suspended, setSuspended] = useState(false);
  // `?next` / `?ref` of the page the X sign-in started from, for that sign-up.
  const [signInContext, setSignInContext] = useState<XSignInContext | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const processedRef = useRef(false);

  /**
   * Land the new session.
   *
   * When the sign-in was started from `/login?addAccount=1` the browser is now
   * holding one more account, and the same cap that governs the email/Google
   * paths has to be applied here — the hook that normally does it keeps its
   * snapshot in a React ref, which this redirect destroyed, so the snapshot came
   * across in sessionStorage instead. Over cap, we undo the swap and leave the
   * user on their original account.
   *
   * A full page load, not a router push: every provider (auth, product analytics, stored
   * accounts) then re-reads the new token instead of racing the old state. And
   * a replace: the spent callback URL must not be a Back target.
   */
  const enterApp = useCallback(async (response: XLoginResponse) => {
    const snapshot = consumeAddAccountSnapshot();
    if (snapshot) {
      const stored = await storeAddedAccount();
      if (stored && exceedsAccountCap(snapshot.previousAccounts, stored)) {
        rollbackAddAccount(snapshot);
        setError(accountCapText(intl));
        setCapExceeded(true);
        setPhase("error");
        return;
      }
    }
    markFullPageNavigation();
    const destination =
      response.requires_welcome ||
      (response.is_new_user && !response.requires_email_verification)
        ? "/welcome"
        : response.is_new_user && response.requires_email_verification
          ? "/app"
          : (safeNextPath(response.next) ?? "/app");
    window.location.replace(destination);
  }, [intl]);

  useEffect(() => {
    if (processedRef.current) return;
    processedRef.current = true;
    // X answered: whatever comes next (in, denied, an error card, /login), it
    // is no Back from X for /register or /login to report.
    clearSameTabLaunch();

    const code = searchParams.get("code");
    const state = searchParams.get("state");
    const oauthError = searchParams.get("error");

    // A reload or Back to a code this tab already sent: X would refuse it, so
    // never re-post. Signed in (often by another tab, whose sign-in reloaded
    // this one) → the app; else → sign in again, where a re-post's error card
    // pointed anyway.
    if (code && isXLoginCodeSpent(code)) {
      if (getAuthToken()) {
        markFullPageNavigation();
        window.location.replace("/app");
      } else {
        router.replace("/login");
      }
      return;
    }

    // Consumed up front so every branch, success included, leaves none behind.
    const context = consumeXSignInContext();

    if (oauthError) {
      clearAddAccountSnapshot();
      toast.error(intl.formatMessage({ id: "connectors.connect.denied", defaultMessage: "Authorization was denied" }));
      router.replace("/login");
      return;
    }

    if (!code || !state) {
      clearAddAccountSnapshot();
      // X came back with neither a code nor an `error` — the denial path above
      // already covers the expected refusal, so this is X or our redirect
      // config misbehaving. No request is made, so the backend cannot see it;
      // the user simply cannot sign in.
      captureWhenReady("$exception", {
        $exception_type: "OAuthCallbackMissingData",
        $exception_message: "X login callback returned neither code nor error",
        $exception_source: "frontend",
        source: "frontend",
        error_origin: "oauth_login",
        platform: "x",
        param_keys: Array.from(searchParams.keys()),
      });
      toast.error(intl.formatMessage({ id: "connectors.connect.no_data", defaultMessage: "No authorization data received" }));
      router.replace("/login");
      return;
    }

    markXLoginCodeSpent(code);
    completeXLogin(code, state)
      .then((response) => {
        if (response.status === "email_required") {
          setPending(response);
          setPhase("email_required");
          return;
        }
        // Parity with the email/Google forms, which fire this for returning
        // users; signups are tracked server-side as user_registered.
        if (!response.is_new_user) {
          captureWhenReady("user_logged_in", { method: "x" });
        }
        void enterApp(response);
      })
      .catch((err) => {
        // Read before clearing: whether this sign-in began as add-account
        // decides which screen a suspended refusal gets (the user is already
        // signed in there, so a sign-up form would be the wrong offer). The key
        // being there is enough — an expired snapshot is still an add-account.
        const wasAddAccount = hasAddAccountSnapshot();
        clearAddAccountSnapshot();
        // A 4xx is an explained refusal from X (suspended account, stale
        // authorization) — show its message rather than reporting an expected
        // outcome to product analytics as a crash. It still gets a product event below:
        // an expired-state/cookie loop that strands sign-ins would otherwise
        // be invisible in Analytics.
        const expected = err instanceof ApiError && err.status < 500;
        // Report through the shared gate, not a bare console.error. A phone that
        // backgrounds this tab during the X-app -> browser handoff kills the
        // inflight POST, which rejects as `TypeError: Load failed` — not an
        // ApiError, so the old check called it unexpected and ErrorReporter
        // forwarded it to product analytics as a crash. api.ts already decided that case
        // is noise and suppressed its own report; reportClientError applies the
        // same filter here (network failure, abort, and 5xx already captured
        // server-side) so only real client-side bugs surface.
        reportClientError("X sign-in failed:", err);
        const rawCode = err instanceof ApiError ? err.detailData?.code : null;
        const code = typeof rawCode === "string" ? rawCode : null;
        // The human message: a coded detail's `message`, never its JSON string.
        const rawMessage = err instanceof ApiError ? err.detailData?.message : null;
        const message =
          typeof rawMessage === "string"
            ? rawMessage
            : err instanceof ApiError
              ? err.detail
              : String(err);
        // Beside the screen, never able to change it.
        // `detail` stays the human message so `detail ILIKE` reads still work.
        try {
          captureWhenReady("x_login_failed", {
            phase: "callback",
            status: err instanceof ApiError ? err.status : null,
            detail: message,
            code,
          });
        } catch {
          // Tracking down must not strand the user on the spinner.
        }
        if (code === X_CONNECTED_ELSEWHERE) {
          // Another Postory account owns this X account: /login says how that
          // account signs in.
          const hint =
            err instanceof ApiError ? parseSignInHint(err.detailData?.owner_hint) : null;
          router.replace(connectedElsewhereLoginPath(hint, wasAddAccount));
          return;
        }
        const isSuspended = code === X_ACCOUNT_SUSPENDED;
        setSignInContext(context);
        setSuspended(isSuspended && !wasAddAccount);
        // Every other refusal shows `err.detail` exactly as before; a suspended
        // add-account sign-in keeps today's card, with the message, not JSON.
        const failed = intl.formatMessage({ id: "auth.x_callback.failed", defaultMessage: "Couldn't sign you in with X. Please try again." });
        setError(
          !expected
            ? failed
            : isSuspended
              ? refusalText(err, intl, message, intl.formatMessage({ id: "auth.x_suspended.body_closed", defaultMessage: "This X account is suspended, so X won't share it with Postory." }))
              : refusalText(err, intl, err.detail, failed),
        );
        setPhase("error");
      });
  }, [searchParams, router, enterApp, intl]);

  const submitEmail = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pending?.ticket || isSubmitting) return;
    setIsSubmitting(true);
    setError(null);
    setEmailTaken(false);
    try {
      await enterApp(await completeXSignup(pending.ticket, email.trim()));
    } catch (err) {
      if (!(err instanceof ApiError) || err.status !== 422) {
        clearAddAccountSnapshot();
      }
      captureWhenReady("x_login_failed", {
        phase: "complete_signup",
        status: err instanceof ApiError ? err.status : null,
        detail: err instanceof ApiError ? err.detail : String(err),
      });
      const failed = intl.formatMessage({ id: "auth.x_callback.signup_failed", defaultMessage: "Something went wrong. Please try again." });
      const taken = err instanceof ApiError && err.status === 409;
      setError(
        err instanceof ApiError
          ? refusalText(
              err,
              intl,
              err.detail,
              taken ? intl.formatMessage({ id: "auth.error.email_taken", defaultMessage: "Email already registered" }) : failed,
            )
          : failed,
      );
      if (err instanceof ApiError) setEmailTaken(taken);
      setIsSubmitting(false);
    }
  };

  return (
    <StatusFrame>
      <div className="w-full">
        {phase === "exchanging" && <SigningIn />}

        {phase === "error" && suspended && (
          <XSuspendedSignup
            nextPath={signInContext?.next}
            source={signInContext?.ref}
          />
        )}

        {phase === "error" && !suspended && (
          <Card data-testid="x-login-status" data-state="error">
            <CardHeader>
              <CardTitle className="text-xl font-semibold">
                {capExceeded
                  ? intl.formatMessage({ id: "auth.callback.cap_title", defaultMessage: "Too many accounts in this browser" })
                  : intl.formatMessage({ id: "auth.callback.failed_title", defaultMessage: "We couldn't finish signing you in" })}
              </CardTitle>
              <CardDescription>{error}</CardDescription>
            </CardHeader>
            <CardContent>
              <Button asChild variant="accent" className="h-12 w-full hover:bg-ink hover:text-background">
                <Link href={capExceeded ? "/app" : "/login"}>
                  {capExceeded
                    ? intl.formatMessage({ id: "auth.layout.back_to_app", defaultMessage: "Back to app" })
                    : intl.formatMessage({ id: "auth.callback.back_to_sign_in", defaultMessage: "Back to sign in" })}
                </Link>
              </Button>
            </CardContent>
          </Card>
        )}

        {phase === "email_required" && (
          <Card data-testid="x-login-status" data-state="email_required">
            <CardHeader>
              <div className="flex items-center gap-3 mb-2">
                <PlatformAvatar
                  platform="x"
                  avatarUrl={pending?.x_avatar_url ?? null}
                  username={pending?.x_username ?? null}
                  displayName={pending?.x_display_name ?? null}
                  size={40}
                />
                <div className="min-w-0">
                  <p className="font-medium truncate">
                    {pending?.x_display_name || pending?.x_username}
                  </p>
                  <p className="text-sm text-muted-foreground truncate">
                    @{pending?.x_username}
                  </p>
                </div>
              </div>
              <CardTitle className="text-xl font-semibold">
                {intl.formatMessage({ id: "auth.x_callback.email_title", defaultMessage: "One last thing — your email" })}
              </CardTitle>
              <CardDescription>
                {intl.formatMessage({
                  id: "auth.x_callback.email_body",
                  defaultMessage:
                    "X didn't share an email address for this account, and we need one for your Postory account: sign-in recovery, receipts, and the alerts you choose to receive.",
                })}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={submitEmail} className="space-y-4">
                <FormInput
                  label={intl.formatMessage({ id: "auth.field.email", defaultMessage: "Email" })}
                  type="email"
                  placeholder={intl.formatMessage({ id: "auth.field.email_placeholder", defaultMessage: "you@example.com" })}
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
                {error && (
                  <div
                    role="alert"
                    data-testid="x-login-email-error"
                    className="rounded-xl border border-destructive/40 bg-destructive/[0.06] p-3 text-sm text-block-text"
                  >
                    {error}
                    {emailTaken && (
                      <>
                        {" "}
                        <Link href="/login" className="underline font-medium">
                          {intl.formatMessage({ id: "browser_handoff.sign_in_instead", defaultMessage: "Sign in instead" })}
                        </Link>
                        .
                      </>
                    )}
                  </div>
                )}
                <Button
                  type="submit"
                  variant="accent"
                  className="h-12 w-full hover:bg-ink hover:text-background"
                  disabled={isSubmitting || !email.trim()}
                >
                  {isSubmitting && (
                    <Loader2 className="size-4 animate-spin mr-2" />
                  )}
                  {intl.formatMessage({ id: "auth.x_callback.create_account", defaultMessage: "Create my account" })}
                </Button>
                <p className="text-center font-mono text-[11px] text-faint">
                  {intl.formatMessage({ id: "auth.x_callback.confirm_hint", defaultMessage: "We'll send a link to confirm it's yours." })}
                </p>
              </form>
            </CardContent>
          </Card>
        )}
      </div>
    </StatusFrame>
  );
}

export default function XCallbackPage() {
  // useSearchParams needs a Suspense boundary at the page level.
  return (
    <Suspense
      fallback={
        <StatusFrame>
          <div className="w-full">
            <SigningIn />
          </div>
        </StatusFrame>
      }
    >
      <XCallbackInner />
    </Suspense>
  );
}
