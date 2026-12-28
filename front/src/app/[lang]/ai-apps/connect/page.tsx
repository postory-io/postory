"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import Link from "@/components/i18n/SiteLink";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertCircle, Loader2 } from "lucide-react";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { useAuth } from "@/hooks/useAuth";
import { signInForMcp } from "@/lib/mcpLogin";
import { isNativeCallback, safeMcpCallback } from "@/lib/mcpCallback";
import { Logo } from "@/components/Logo";
import { McpLogoTile } from "@/components/mcp/McpLogoTile";
import { McpPermissionRow } from "@/components/mcp/McpPermissionRow";
import { useFirstAsks } from "@/components/mcp/useFirstAsks";
import { useAllowGuard } from "@/components/mcp/useAllowGuard";
import { consentScopes, permissionRows } from "@/components/mcp/permissions";
import { Button } from "@/components/ui/button";
import "../consent.css";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  ApiError,
  apiRequest,
  getAuthToken,
  markFullPageNavigation,
} from "@/services/api";
import { isEmailNotVerified } from "@/services/apiError";
import { setPendingAuthNext } from "@/lib/pendingAuthNext";
import { rememberInterruptedPage } from "@/lib/signupWelcome";
import { resendVerification } from "@/services/auth";
import { captureWhenReady } from "@/lib/analyticsReady";
import { captureVerificationResendFailed } from "@/lib/authFailureTelemetry";

/**
 * An MCP connection reaches only the signed-in user's own data, whoever they
 * are: the page reads nothing of who they are past that.
 */
interface McpOAuthTxnInfo {
  user_id: string;
  email: string;
  is_reconnect: boolean;
  queued_deliveries: number;
  client_name: string | null;
  scopes: string[];
  /** The user's connected handles (X, Threads, Bluesky, LinkedIn); the grant reaches all of them (display only). */
  x_handles?: string[];
  /** Where Allow sends the authorization code: the callback's host. */
  redirect_host?: string | null;
  /** The callback is on the user's own computer (loopback). */
  redirect_local?: boolean;
  /** The host is a known AI app's and backs `client_name`. */
  name_verified?: boolean;
  /** The app asked for Claude's directory address: its narrower rows. */
  listing?: boolean;
}

interface McpOAuthConsentResponse {
  redirect_url: string;
}

//: `verify`: signed in, email not confirmed yet — both consent routes answer 401
//`email_not_verified` (get_current_active_user). Not a lost session: sending:
//them to /login only signed them in again and back here, a loop.
type Phase = "loading" | "ready" | "submitting" | "handoff" | "expired" | "error" | "verify";


/**
 * `mcp_oauth_consent_failed` — which phase broke and why, as a reason code and
 * an HTTP status only. The server records its own `mcp_consent_failed` too;
 * this copy also sees what never reaches it (no txn, an unsafe callback).
 */
function captureConsentFailed(
  stage: "view" | "submit",
  reason: "missing_txn" | "expired" | "error" | "unsafe_callback" | "email_not_verified",
  httpStatus: number | null = null
) {
  // The view stage fires as the page opens, before analytics.init: held for it.
  captureWhenReady("mcp_oauth_consent_failed", { stage, reason, http_status: httpStatus });
}

function failurePhase(error: unknown): { phase: Phase; status: number | null } {
  const status = error instanceof ApiError ? error.status : null;
  return { phase: status === 404 ? "expired" : "error", status };
}

/**
 * OAuth consent page for MCP connectors (`/ai-apps/connect?txn=<id>`).
 *
 * The backend's /mcp/authorize parks the connector's request in Redis and
 * 302s the browser here. We authenticate with the normal session, show what
 * the connector gets, and on Allow the backend mints the single-use code —
 * then we top-level-navigate to the connector's redirect_uri (assign, not a
 * form POST: the CSP's form-action 'self' would block the external submit).
 */
function McpConnectContent() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const txnId = searchParams.get("txn");
  const viewToken = useRef<string | null>(null);
  const [appCallback, setAppCallback] = useState("");
  const { user, isLoading: authLoading } = useAuth();
  const intl = useIntl();

  const [phase, setPhase] = useState<Phase>("loading");
  const [info, setInfo] = useState<McpOAuthTxnInfo | null>(null);
  //: The optional scopes the user has ticked. Seeded with every optional scope
  //: the parked request carries — a box for a permission the client never
  //: requested would grant nothing, so it is not rendered either.
  const [approved, setApproved] = useState<string[]>([]);
  const [resend, setResend] = useState<"idle" | "sending" | "sent" | "failed">("idle");

  // The one screen everyone connecting passes: say what to ask first, since
  // most go straight back to their app and never see /welcome or /ai-apps again.
  // The post job, not replies: it works on a new account.
  const asks = useFirstAsks(phase === "ready" && (info?.x_handles?.length ?? 0) > 0);
  const firstAsk = info?.x_handles?.length ? asks?.find((ask) => ask.id !== "replies") : undefined;

  const allowMayClick = useAllowGuard(phase === "ready");

  // With no txn this page has nothing to approve: a link to it from a letter or
  // a bookmark (all four launch-letter clicks landed here) goes on
  // to the AI apps page, which signs the user in first when needed.
  useEffect(() => {
    if (txnId) return;
    captureConsentFailed("view", "missing_txn");
    router.replace("/settings/ai-apps");
  }, [txnId, router]);

  useEffect(() => {
    if (!txnId || authLoading) return;
    if (!getAuthToken()) {
      signInForMcp(txnId);
      return;
    }
    if (!user) {
      // Auth bootstrap retains a valid token after a network outage. Do not
      // destroy that session merely because /me could not be loaded.
      captureConsentFailed("view", "error");
      setPhase("error");
      return;
    }
    if (user.awaits_first_plan && user.is_email_verified) {
      // A new account opens nothing before its trial, this consent included
      // (`view_mode._NEEDS_FIRST_PLAN`): Allow would only meet a 403 and
      // "Something went wrong". The trial step names the waiting app and comes
      // back here once it starts.
      rememberInterruptedPage(user, `/ai-apps/connect?txn=${encodeURIComponent(txnId)}`);
      router.replace("/welcome");
      return;
    }
    let cancelled = false;
    const token = getAuthToken();
    viewToken.current = token;
    setInfo(null);
    setPhase("loading");
    apiRequest<McpOAuthTxnInfo>(`/api/mcp/oauth/txn/${encodeURIComponent(txnId)}?view=true`)
      .then((data) => {
        if (cancelled) return;
        if (token !== getAuthToken() || data.user_id !== user.id) {
          window.location.reload();
          return;
        }
        setInfo(data);
        // `consentScopes`: a request that offers a row without the row it
        // needs must not start with a ticked box the backend would drop.
        // Every optional row starts ticked; the drafts row is
        // granted whatever this page sends (`routes/mcp_oauth`, `REQUIRED_SCOPES`).
        setApproved(consentScopes(permissionRows(Boolean(data.listing))
          .filter((item) => !item.locked && data.scopes.includes(item.scope)).map((item) => item.scope)));
        setPhase("ready");
      })
      .catch((error) => {
        if (cancelled) return;
        const failure = failurePhase(error);
        if (isEmailNotVerified(error)) {
          captureConsentFailed("view", "email_not_verified", 401);
          setPhase("verify");
          return;
        }
        if (failure.status === 401) {
          signInForMcp(txnId);
          return;
        }
        captureConsentFailed("view", failure.phase === "expired" ? "expired" : "error", failure.status);
        setPhase(failure.phase);
      });
    return () => { cancelled = true; };
  }, [txnId, authLoading, user?.id]);

  const submit = (approve: boolean) => {
    if (!txnId || !info || authLoading) return;
    if (viewToken.current !== getAuthToken() || info.user_id !== user?.id) {
      setInfo(null);
      window.location.reload();
      return;
    }
    setPhase("submitting");
    // Denying sends no scopes: there is nothing to approve, and the backend
    // discards the transaction either way.
    const approvedScopes = approve ? approved : [];
    apiRequest<McpOAuthConsentResponse>("/api/mcp/oauth/consent", {
      method: "POST",
      body: { txn_id: txnId, approve, approved_scopes: approvedScopes, expected_user_id: info.user_id },
    })
      .then((response) => {
        const callback = safeMcpCallback(response.redirect_url);
        if (!callback) {
          captureConsentFailed("submit", "unsafe_callback");
          setPhase("error");
          return;
        }
        analytics.capture("mcp_oauth_consent_submitted", {
          approved: approve,
          approved_scopes: approvedScopes,
        });
        if (isNativeCallback(callback)) {
          // The browser asks to open the app and this page stays: say where to go, with a second try.
          setAppCallback(callback);
          setPhase("handoff");
        } else {
          markFullPageNavigation();
        }
        window.location.assign(callback);
      })
      .catch((error) => {
        const failure = failurePhase(error);
        if (isEmailNotVerified(error)) {
          captureConsentFailed("submit", "email_not_verified", 401);
          setPhase("verify");
          return;
        }
        if (failure.status === 401) {
          signInForMcp(txnId);
          return;
        }
        if (failure.status === 409) {
          setInfo(null);
          window.location.reload();
          return;
        }
        captureConsentFailed("submit", failure.phase === "expired" ? "expired" : "error", failure.status);
        setPhase(failure.phase);
      });
  };

  const sendLinkAgain = async () => {
    if (!user?.email) return;
    setResend("sending");
    // The confirmation link brings them back here, not to /app (ACTIVATION: an X sign-up
    // from an AI-app connect left unconfirmed 12-10); the txn may have expired, the page says so.
    setPendingAuthNext(`/ai-apps/connect?txn=${encodeURIComponent(txnId ?? "")}`);
    try {
      await resendVerification(user.email);
      setResend("sent");
    } catch (error) {
      captureVerificationResendFailed(error, "ai_apps_connect");
      setResend("failed");
    }
  };

  if (!txnId) return null;
  const failed = phase === "expired" || phase === "error";
  const clientName =
    info?.client_name || intl.formatMessage({ id: "mcp.connect.unknown_app", defaultMessage: "An AI app" });
  const handles = info?.x_handles ?? [];

  return (
    <main className="mc-ground flex flex-col items-center justify-center px-4 py-10">
      <Link href="/" className="mb-8">
        <Logo className="text-ink" hideIcon />
      </Link>
      <Card className="mc-card w-full max-w-md">
        <CardHeader>
          <CardTitle className="flex items-center gap-2.5">
            {phase === "loading" && <Loader2 className="size-5 animate-spin" />}
            {failed && <AlertCircle className="size-5 text-block-text" />}
            {!failed && phase !== "loading" && (
              // The generic MCP tile, never a vendor logo: `client_name` is
              // self-declared and unverified, and this is the screen where the
              // user grants access — a borrowed logo would vouch for it.
              <McpLogoTile className="size-7 rounded-lg" iconClassName="size-4" />
            )}
            {failed
              ? intl.formatMessage({ id: "mcp.connect.title_failed", defaultMessage: "Connection request unavailable" })
              : phase === "verify"
                ? intl.formatMessage({ id: "mcp.connect.verify_title", defaultMessage: "Confirm your email first" })
                : intl.formatMessage({ id: "mcp.connect.title", defaultMessage: "Connect to Postory" })}
          </CardTitle>
          <CardDescription>
            {phase === "verify"
              ? intl.formatMessage(
                  {
                    id: "mcp.connect.verify_line",
                    defaultMessage: "Open the link we sent to {email} (check spam too), then start the connection again from your AI app.",
                  },
                  { email: user?.email ?? "" },
                )
              : phase === "expired"
              ? intl.formatMessage({
                  id: "mcp.connect.expired",
                  defaultMessage: "This connection request is invalid or has expired. Start the connection again from your AI app.",
                })
              : phase === "error"
                ? intl.formatMessage({
                    id: "mcp.connect.error",
                    defaultMessage: "Something went wrong. Start the connection again from your AI app.",
                  })
                : phase === "loading"
                  ? intl.formatMessage({ id: "mcp.connect.checking", defaultMessage: "Checking the connection request…" })
                  : phase === "handoff"
                  ? intl.formatMessage({ id: "mcp.connect.handoff", defaultMessage: "Go back to your app to finish. If it did not open, open it here." })
                  : intl.formatMessage(
                      {
                        id: "mcp.connect.intro",
                        defaultMessage: "{app} wants to connect to your Postory account. Choose what it may do.",
                      },
                      { app: clientName },
                    )}
          </CardDescription>
          {phase === "ready" && info && (
            // `client_name` is self-declared by an unauthenticated registration:
            // the host the code goes to is the one fact the card can vouch for.
            <p className="mt-2 text-sm" data-testid="consent-redirect">
              {info.redirect_local
                ? intl.formatMessage({
                    id: "mcp.connect.return_local",
                    defaultMessage: "You’ll return to an app on this computer.",
                  })
                : intl.formatMessage(
                    { id: "mcp.connect.return_host", defaultMessage: "You’ll return to {host}." },
                    { host: <b className="font-mono break-all">{info.redirect_host}</b> },
                  )}
              {!info.redirect_local && !info.name_verified && (
                <>
                  {" "}
                  <span className="text-block-text" data-testid="consent-unverified">
                    {intl.formatMessage({
                      id: "mcp.connect.name_unverified",
                      defaultMessage: "Postory can’t verify this app’s name: allow only if you trust {host}.",
                    }, { host: info.redirect_host })}
                  </span>
                </>
              )}
            </p>
          )}
          {/* In the header, above the fold: most press Allow within seconds. */}
          {phase === "ready" && firstAsk && (
            <p className="mt-2 text-sm" data-testid="consent-first-ask">
              {intl.formatMessage(
                { id: "mcp.connect.first_ask", defaultMessage: "After you allow, ask your AI app: “{ask}”" },
                { ask: firstAsk.text },
              )}
            </p>
          )}
        </CardHeader>
        {phase === "ready" && info && !authLoading && info.user_id === user?.id && (
          <CardContent className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span className="min-w-0 break-words">{intl.formatMessage({ id: "mcp.connect.signed_in", defaultMessage: "Signed in as {email}" }, { email: info.email })}</span>
              <Button variant="link" className="h-auto p-0" onClick={() => signInForMcp(txnId!)}>
                {intl.formatMessage({ id: "mcp.connect.switch_account", defaultMessage: "Use another account" })}
              </Button>
            </div>
            {info.is_reconnect && (
              <p className="mc-note" data-testid="consent-reconnect">
                {intl.formatMessage({ id: "mcp.connect.reconnect_warning", defaultMessage: "Allow replaces this app’s existing connection immediately, even if you do not finish connecting in the AI app. Its queued deliveries will be cancelled; {count} are queued now. Repeats, Auto-plugs and auto-scheduling RSS feeds it set stop. Deliveries already in progress may finish. To send cancelled posts, reconnect and approve them again." }, { count: info.queued_deliveries })}
              </p>
            )}
            <div className="mc-perms space-y-3">
              {permissionRows(Boolean(info.listing)).filter(
                (item) => item.locked || info.scopes.includes(item.scope)
              ).map((item) => {
                // A row that needs another one is only usable while that one is
                // ticked: the backend drops it otherwise (`scopes.drop_unmet`
                // at consent), so a box left ticked here would grant nothing.
                // The locked drafts row counts as held — it is always granted.
                const requirementMissing =
                  item.requires !== undefined &&
                  !approved.includes(item.requires) &&
                  !permissionRows(Boolean(info.listing)).some(
                    (row) => row.scope === item.requires && row.locked
                  );
                return (
                  <McpPermissionRow
                    key={item.scope}
                    label={intl.formatMessage({ id: item.labelId, defaultMessage: item.label })}
                    hint={intl.formatMessage({ id: item.hintId, defaultMessage: item.hint })}
                    brief={intl.formatMessage({ id: item.briefId, defaultMessage: item.brief })}
                    detailsLabel={intl.formatMessage({ id: "mcp.scope.details", defaultMessage: "Everything it covers" })}
                    // `requiresConsentNoteId`, not the Settings note: that one
                    // tells the user to reconnect the app, which is nonsense on
                    // the screen where the app is being connected. Here the fix
                    // is the box above, so the note says to tick it.
                    note={
                      requirementMissing && item.requiresConsentNoteId
                        ? intl.formatMessage({
                            id: item.requiresConsentNoteId,
                            defaultMessage: item.requiresConsentNote,
                          })
                        : undefined
                    }
                    checked={item.locked || approved.includes(item.scope)}
                    // Locked and merely disabled look different on purpose: a
                    // required row is inert for good, a row waiting on its
                    // requirement is a choice the user can still reach.
                    locked={item.locked}
                    disabled={item.locked || requirementMissing}
                    testId={`consent-scope-${item.scope}`}
                    onCheckedChange={(checked) =>
                      setApproved((current) =>
                        consentScopes(
                          checked
                            ? [...current, item.scope]
                            : current.filter((scope) => scope !== item.scope)
                        )
                      )
                    }
                  />
                );
              })}
            </div>
            {handles.length === 0 && (
              // Nothing this grant covers exists yet: every MCP read and write
              // resolves the caller's connections (`mcp_grants.x_handles` lists
              // every publishing network), so with none connected the
              // app is allowed but reaches only the public-handle checks
              // (`errors.SETUP_STATES` answers the rest). Allow and
              // Deny stay live — the OAuth transaction is the user's to finish.
              // The link opens a new tab on purpose: navigating away here
              // abandons the parked `txn` and the connector gets no code.
              <p className="mc-note" data-testid="consent-no-account">
                {intl.formatMessage({
                  id: "mcp.connect.no_x_account",
                  defaultMessage:
                    "No channel is connected to Postory yet. You can allow this app now: it can check any public X account. Drafts and publishing work on any channel you connect; reading your posts and answering the replies people leave you work on X, Threads, Bluesky, Instagram and Facebook.",
                })}{" "}
                <Link
                  href="/settings/channels"
                  target="_blank"
                  rel="noopener"
                  className="underline underline-offset-2"
                >
                  {intl.formatMessage({
                    id: "mcp.connect.connect_x_account",
                    defaultMessage: "Connect a channel",
                  })}
                </Link>
              </p>
            )}
            {handles.length > 0 && (
              // A grant is per user, not per account: with several accounts
              // the app reaches every one, and any connected later. The labels
              // may be on any publishing network; drafts and publishing work
              // on all, the archive reads on X, Threads, Bluesky, Instagram, Facebook, TikTok and Pinterest.
              <p className="text-sm" data-testid="consent-reach">
                {intl.formatMessage(
                  {
                    id: "mcp.connect.reach",
                    defaultMessage:
                      "{count, plural, one {This app can reach {accounts} and any channel you connect later.} other {This app can reach {accounts}, and any channel you connect later.}} Drafts and publishing work on all of them; reading your posts and answering the replies people leave you work on X, Threads, Bluesky, Instagram and Facebook.",
                  },
                  {
                    count: handles.length,
                    accounts: intl.formatList(handles, { type: "unit", style: "short" }),
                  }
                )}
              </p>
            )}
            <p className="mc-fine">
              {intl.formatMessage({
                id: "mcp.connect.fine_print",
                defaultMessage: "You can change these permissions, or disconnect the app, in Postory under Settings → AI agents.",
              })}
            </p>
            <div className="mc-actions">
              <Button variant="outline" className="flex-1" onClick={() => submit(false)}>
                {intl.formatMessage({ id: "mcp.connect.deny", defaultMessage: "Deny" })}
              </Button>
              <Button className="flex-1" onClick={() => allowMayClick() && submit(true)}>
                {intl.formatMessage({ id: "mcp.connect.allow", defaultMessage: "Allow" })}
              </Button>
            </div>
          </CardContent>
        )}
        {failed && (
          // The failed states rendered a header and nothing else, so the card
          // was a dead end with no way back into the product.
          <CardContent>
            <Link href="/settings/ai-apps" className="mc-link tap-target inline-block pointer-coarse:py-1">
              {intl.formatMessage({ id: "mcp.connect.back", defaultMessage: "Go to AI apps" })}
            </Link>
          </CardContent>
        )}
        {phase === "verify" && (
          <CardContent className="space-y-3" data-testid="consent-verify">
            <Button
              className="w-full"
              onClick={sendLinkAgain}
              disabled={!user?.email || resend === "sending" || resend === "sent"}
            >
              {resend === "sending"
                ? intl.formatMessage({ id: "start.band.verify.sending", defaultMessage: "Sending…" })
                : resend === "sent"
                  ? intl.formatMessage({ id: "start.band.verify.sent", defaultMessage: "Sent. Check your inbox." })
                  : intl.formatMessage({ id: "start.band.verify.cta", defaultMessage: "Send the link again" })}
            </Button>
            {resend === "failed" && (
              <p className="text-sm text-block-text">
                {intl.formatMessage({ id: "start.band.verify.failed", defaultMessage: "Couldn’t send the email. Please try again." })}
              </p>
            )}
            <Button variant="link" className="h-auto p-0" onClick={() => signInForMcp(txnId)}>
              {intl.formatMessage({ id: "mcp.connect.switch_account", defaultMessage: "Use another account" })}
            </Button>
          </CardContent>
        )}
        {phase === "handoff" && (
          <CardContent data-testid="consent-handoff">
            <Button className="w-full" onClick={() => window.location.assign(appCallback)}>
              {intl.formatMessage({ id: "mcp.connect.open_app", defaultMessage: "Open the app" })}
            </Button>
          </CardContent>
        )}
        {phase === "submitting" && (
          <CardContent className="flex justify-center">
            <Loader2 className="size-5 animate-spin" />
          </CardContent>
        )}
      </Card>
    </main>
  );
}

/** What the server sends: the card until the request's id is read from the URL. */
function ConnectLoading() {
  const intl = useIntl();
  return (
    <main className="mc-ground flex flex-col items-center justify-center px-4 py-10">
      <Link href="/" className="mb-8">
        <Logo className="text-ink" hideIcon />
      </Link>
      <Card className="mc-card w-full max-w-md">
        <CardHeader>
          <CardTitle className="flex items-center gap-2.5">
            <Loader2 className="size-5 animate-spin" />
            {intl.formatMessage({ id: "mcp.connect.title", defaultMessage: "Connect to Postory" })}
          </CardTitle>
          <CardDescription>
            {intl.formatMessage({ id: "mcp.connect.checking", defaultMessage: "Checking the connection request…" })}
          </CardDescription>
        </CardHeader>
      </Card>
    </main>
  );
}

export default function McpConnectPage() {
  // useSearchParams needs a Suspense boundary at the page level.
  return (
    <Suspense fallback={<ConnectLoading />}>
      <McpConnectContent />
    </Suspense>
  );
}
