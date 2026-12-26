"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useIntl, type IntlShape } from "react-intl";
import { Check, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { StatusFrame } from "@/components/auth/StatusFrame";
import { Button } from "@/components/ui/button";
import { PlatformBadge } from "@/components/ui/platform-badge";
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig";
import { refusalText } from "@/lib/apiErrorText";
import { captureWhenReady } from "@/lib/analyticsReady";
import { cn } from "@/lib/utils";
import { ApiError, getAuthToken, markFullPageNavigation } from "@/services/api";
import {
  consumeOAuthConnectWay,
  consumeOAuthEntryPoint,
  consumeOAuthReturnPath,
  notifyConnectorsChanged,
  setOAuthConnectWay,
  setOAuthEntryPoint,
} from "@/services/connectors";
import {
  GOOGLE_BUSINESS_ERROR,
  googleBusinessCallback,
  googleBusinessSelect,
  type GoogleBusinessCandidate,
} from "@/services/googleBusiness";

const NETWORK = "google_business";
const ROW_BUTTON = "h-11 sm:h-10";

type Problem =
  | { code: "cancelled" | "state_invalid" | "not_available" | "slot_limit" | "api_unavailable" }
  | { code: "failed"; detail?: string };

type State =
  | { kind: "loading" }
  | { kind: "select"; grantId: string; candidates: GoogleBusinessCandidate[] }
  | { kind: "problem"; problem: Problem };

function problemOf(err: unknown, intl: IntlShape): Problem {
  if (!(err instanceof ApiError)) return { code: "failed" };
  if (err.code === GOOGLE_BUSINESS_ERROR.stateInvalid) return { code: "state_invalid" };
  if (err.code === GOOGLE_BUSINESS_ERROR.networkNotAvailable) return { code: "not_available" };
  if (err.code === GOOGLE_BUSINESS_ERROR.apiUnavailable) return { code: "api_unavailable" };
  if (err.code === "social_account_limit") return { code: "slot_limit" };
  // A 4xx, or a coded Google failure (a listing Google refused), carries the server's plain sentence.
  const coded = Boolean(err.code?.startsWith("google_business_"));
  return { code: "failed", detail: err.status < 500 || coded ? refusalText(err, intl, err.detail, "") : undefined };
}

function homePathFor(entryPoint: string | undefined): string {
  return entryPoint === "welcome" ? "/welcome" : "/settings/channels";
}

/**
 * `/accounts/google_business/callback`: Google's code spent once, then the
 * locations to connect (one connects at once), or what went wrong.
 */
export function GoogleBusinessCallbackView() {
  const intl = useIntl();
  const searchParams = useSearchParams();
  const router = useRouter();
  const [state, setState] = useState<State>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const processedRef = useRef(false);
  const attemptRef = useRef<{ entryPoint?: string; returnPath?: string }>({});
  const label = PLATFORM_CONNECT_CONFIG[NETWORK].label;

  const fail = useCallback((problem: Problem, status?: number) => {
    captureWhenReady("oauth_connect_failed", {
      platform: NETWORK, connect_way: NETWORK, entry_point: attemptRef.current.entryPoint, reason: problem.code, status,
    });
    setState({ kind: "problem", problem });
  }, []);

  const finish = useCallback((connected: number) => {
    notifyConnectorsChanged();
    toast.success(intl.formatMessage(
      {
        id: "connectors.meta.connected",
        defaultMessage: "{count, plural, one {{platform} connected} other {# {platform} channels connected}}",
      },
      { count: Math.max(connected, 1), platform: label },
    ));
    router.replace(homePathFor(attemptRef.current.entryPoint));
  }, [intl, label, router]);

  useEffect(() => {
    if (processedRef.current) return;
    processedRef.current = true;
    consumeOAuthConnectWay();
    attemptRef.current = { entryPoint: consumeOAuthEntryPoint(), returnPath: consumeOAuthReturnPath() };
    const code = searchParams.get("code");
    const stateParam = searchParams.get("state");
    if (searchParams.get("error")) {
      queueMicrotask(() => fail({ code: "cancelled" }));
      return;
    }
    if (!code || !stateParam) {
      queueMicrotask(() => fail({ code: "state_invalid" }));
      return;
    }
    if (!getAuthToken()) {
      // The backend never sees this one: no request is made.
      captureWhenReady("oauth_connect_failed", {
        platform: NETWORK, connect_way: NETWORK, entry_point: attemptRef.current.entryPoint, reason: "no_session",
      });
      toast.error(intl.formatMessage(
        { id: "connectors.meta.no_session", defaultMessage: "Sign in to Postory, then connect {platform} again" },
        { platform: label },
      ));
      router.replace("/login");
      return;
    }
    googleBusinessCallback(code, stateParam, attemptRef.current.entryPoint)
      .then((response) => {
        if (response.status === "connected") finish(response.connections.length);
        else setState({ kind: "select", grantId: response.grant_id ?? "", candidates: response.candidates });
      })
      .catch((err: unknown) => {
        // A refusal the server named (a 4xx, or Google not yet open) is the panel, not an error.
        if (!(err instanceof ApiError && (err.status < 500 || err.code))) console.error(`${label} connection failed:`, err);
        fail(problemOf(err, intl), err instanceof ApiError ? err.status : undefined);
      });
  }, [fail, finish, intl, label, router, searchParams]);

  const select = async (ids: string[]) => {
    if (state.kind !== "select" || busy) return;
    setBusy(true);
    try {
      const { connections } = await googleBusinessSelect(state.grantId, ids);
      finish(connections.length);
    } catch (err) {
      const problem = problemOf(err, intl);
      if (problem.code !== "slot_limit") fail(problem, err instanceof ApiError ? err.status : undefined);
    } finally {
      setBusy(false);
    }
  };

  const retry = async () => {
    setBusy(true);
    try {
      const { auth_url } = await PLATFORM_CONNECT_CONFIG[NETWORK].getAuthUrl();
      const { entryPoint, returnPath } = attemptRef.current;
      setOAuthEntryPoint(entryPoint, returnPath ?? homePathFor(entryPoint));
      setOAuthConnectWay(NETWORK);
      markFullPageNavigation();
      window.location.assign(auth_url);
    } catch (err) {
      const expected = err instanceof ApiError && err.status < 500;
      const failed = intl.formatMessage({
        id: "connectors.connect.start_failed", defaultMessage: "Failed to start connection flow",
      });
      toast.error(expected ? refusalText(err, intl, err.detail, failed) : failed);
      setBusy(false);
    }
  };

  const leave = () => router.replace(attemptRef.current.returnPath ?? homePathFor(attemptRef.current.entryPoint));

  return (
    <StatusFrame>
      <div className="pa-status-box flex flex-col items-center gap-4 text-center">
        <PlatformBadge platform={NETWORK} size={40} />
        {state.kind === "problem" ? (
          <ProblemPanel problem={state.problem} label={label} busy={busy} onRetry={() => void retry()} onBack={leave} />
        ) : (
          <>
            {state.kind === "loading" && <Loader2 className="size-6 animate-spin text-spot-text" />}
            <p className="text-sm text-muted-foreground" data-testid="oauth-callback-status" data-state={state.kind}>
              {state.kind === "select"
                ? intl.formatMessage({ id: "connectors.meta.choosing", defaultMessage: "Choose what to connect…" })
                : intl.formatMessage(
                    { id: "connectors.meta.connecting", defaultMessage: "Connecting {platform}…" },
                    { platform: label },
                  )}
            </p>
          </>
        )}
      </div>
      {state.kind === "select" && (
        <LocationPicker
          candidates={state.candidates}
          busy={busy}
          onSubmit={(ids) => void select(ids)}
          onCancel={leave}
          onRetry={() => void retry()}
        />
      )}
    </StatusFrame>
  );
}

function LocationPicker({ candidates, busy, onSubmit, onCancel, onRetry }: {
  candidates: GoogleBusinessCandidate[];
  busy: boolean;
  onSubmit: (ids: string[]) => void;
  onCancel: () => void;
  onRetry: () => void;
}) {
  const intl = useIntl();
  const [picked, setPicked] = useState<string[]>(() => (candidates.length === 1 ? [candidates[0].id] : []));
  const toggle = (id: string) =>
    setPicked((current) => (current.includes(id) ? current.filter((p) => p !== id) : [...current, id]));
  const title = intl.formatMessage({
    id: "connectors.google_business.picker.title", defaultMessage: "Choose business locations",
  });

  return (
    <ResponsiveModal open onOpenChange={(open) => !open && !busy && onCancel()}>
      <ResponsiveModalContent data-testid="google-business-picker">
        <ResponsiveModalHeader>
          <ResponsiveModalTitle>{title}</ResponsiveModalTitle>
          {candidates.length > 0 && (
            <ResponsiveModalDescription className="text-sm text-muted-foreground">
              {intl.formatMessage({
                id: "connectors.google_business.picker.description", defaultMessage: "Pick the locations to post to.",
              })}
            </ResponsiveModalDescription>
          )}
        </ResponsiveModalHeader>
        {candidates.length === 0 ? (
          <div className="mt-4 space-y-4" data-testid="google-business-picker-empty">
            <div className="space-y-1.5">
              <p className="text-sm font-medium text-ink">
                {intl.formatMessage({
                  id: "connectors.google_business.empty.title", defaultMessage: "No business locations found",
                })}
              </p>
              <p className="text-sm text-muted-foreground">
                {intl.formatMessage({
                  id: "connectors.google_business.empty.body",
                  defaultMessage: "This Google account manages no Business Profile. Sign in with the account that does.",
                })}
              </p>
            </div>
            <div className="flex flex-col-reverse gap-3 pt-2 sm:flex-row sm:justify-end">
              <Button variant="outline" className={ROW_BUTTON} onClick={onCancel} disabled={busy}>
                {intl.formatMessage({ id: "connectors.meta.back", defaultMessage: "Back" })}
              </Button>
              <Button className={ROW_BUTTON} onClick={onRetry} disabled={busy}>
                {intl.formatMessage({ id: "connectors.meta.try_again", defaultMessage: "Try again" })}
              </Button>
            </div>
          </div>
        ) : (
          <div className="mt-4 space-y-4">
            <ul role="group" aria-label={title} className="max-h-[50dvh] space-y-2 overflow-y-auto">
              {candidates.map((candidate) => {
                const on = picked.includes(candidate.id);
                return (
                  <li key={candidate.id}>
                    <button
                      type="button"
                      role="checkbox"
                      aria-checked={on}
                      data-testid="google-business-candidate"
                      data-candidate-id={candidate.id}
                      disabled={busy}
                      onClick={() => toggle(candidate.id)}
                      className={cn(
                        "flex w-full min-w-0 items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition-colors",
                        on ? "border-spot-text bg-spot-text/[0.06]" : "border-line2 hover:border-spot-text/40",
                      )}
                    >
                      <PlatformBadge platform={NETWORK} size={36} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-ink">{candidate.name || candidate.id}</span>
                        {candidate.address && (
                          <span className="block truncate text-xs text-muted-foreground">{candidate.address}</span>
                        )}
                      </span>
                      {candidate.already_connected && (
                        <span className="shrink-0 rounded-full bg-run-text/10 px-2 py-0.5 text-[11px] font-medium text-run-text">
                          {intl.formatMessage({ id: "connectors.meta.picker.connected", defaultMessage: "Connected" })}
                        </span>
                      )}
                      <span
                        aria-hidden
                        className={cn(
                          "flex size-5 shrink-0 items-center justify-center rounded-[2px] border",
                          on ? "border-spot-text bg-accent text-accent-foreground" : "border-input bg-card",
                        )}
                      >
                        {on && <Check className="size-3.5" strokeWidth={3} />}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
            <div className="flex flex-col-reverse gap-3 pt-2 sm:flex-row sm:justify-end">
              <Button variant="outline" className={ROW_BUTTON} onClick={onCancel} disabled={busy}>
                {intl.formatMessage({ id: "connectors.drawer.cancel", defaultMessage: "Cancel" })}
              </Button>
              <Button
                className={ROW_BUTTON}
                disabled={busy || picked.length === 0}
                onClick={() => onSubmit(picked)}
                data-testid="google-business-picker-submit"
              >
                {busy && <Loader2 className="mr-1.5 size-4 animate-spin" />}
                {intl.formatMessage(
                  {
                    id: "connectors.google_business.picker.connect",
                    defaultMessage: "{count, plural, =0 {Connect} one {Connect # location} other {Connect # locations}}",
                  },
                  { count: picked.length },
                )}
              </Button>
            </div>
          </div>
        )}
      </ResponsiveModalContent>
    </ResponsiveModal>
  );
}

function ProblemPanel({ problem, label, busy, onRetry, onBack }: {
  problem: Problem;
  label: string;
  busy: boolean;
  onRetry: () => void;
  onBack: () => void;
}) {
  const intl = useIntl();
  const values = { platform: label };
  let title: string;
  let body: string | null = null;
  switch (problem.code) {
    case "cancelled":
      title = intl.formatMessage({ id: "connectors.meta.problem.cancelled_title", defaultMessage: "Connection cancelled" });
      body = intl.formatMessage(
        { id: "connectors.meta.problem.cancelled_body", defaultMessage: "{platform} wasn't connected." }, values,
      );
      break;
    case "state_invalid":
      title = intl.formatMessage({ id: "connectors.meta.problem.expired_title", defaultMessage: "This sign-in has expired" });
      body = intl.formatMessage({ id: "connectors.meta.problem.expired_body", defaultMessage: "Start the connection again." });
      break;
    case "not_available":
      title = intl.formatMessage(
        { id: "connectors.meta.problem.not_available_title", defaultMessage: "{platform} isn't available yet" }, values,
      );
      break;
    case "api_unavailable":
      title = intl.formatMessage({
        id: "connectors.google_business.problem.api_title",
        defaultMessage: "Google hasn't enabled Business Profile access for Postory yet",
      });
      body = intl.formatMessage({
        id: "connectors.google_business.problem.api_body",
        defaultMessage: "Your Google sign-in worked. Locations can be connected once Google approves Postory.",
      });
      break;
    case "slot_limit":
      title = intl.formatMessage({ id: "connectors.meta.problem.paid_channel_title", defaultMessage: "All your channels are in use" });
      body = intl.formatMessage({
        id: "connectors.meta.problem.paid_channel_body", defaultMessage: "Disconnect one or get room for more on the Channels page, then try again.",
      });
      break;
    default:
      title = intl.formatMessage(
        { id: "connectors.meta.problem.failed_title", defaultMessage: "Couldn't connect {platform}" }, values,
      );
      body = problem.detail || null;
  }
  return (
    <div className="space-y-4" data-testid="google-business-callback-problem" data-problem={problem.code}>
      <div className="space-y-1.5">
        <p className="text-base font-medium text-ink">{title}</p>
        {body && <p className="text-sm text-muted-foreground">{body}</p>}
      </div>
      <div className="flex flex-col-reverse justify-center gap-3 sm:flex-row">
        <Button variant="outline" className="h-11 sm:h-10" onClick={onBack} disabled={busy}>
          {intl.formatMessage({ id: "connectors.meta.back", defaultMessage: "Back" })}
        </Button>
        {problem.code !== "not_available" && problem.code !== "api_unavailable" && (
          <Button className="h-11 sm:h-10" onClick={onRetry} disabled={busy}>
            {busy && <Loader2 className="mr-1.5 size-4 animate-spin" />}
            {intl.formatMessage({ id: "connectors.meta.try_again", defaultMessage: "Try again" })}
          </Button>
        )}
      </div>
    </div>
  );
}
