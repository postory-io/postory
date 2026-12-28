"use client";

import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { StatusFrame } from "@/components/auth/StatusFrame";
import { Button } from "@/components/ui/button";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig";
import { MetaAccountPicker } from "@/components/connectors/meta/MetaAccountPicker";
import {
  useMetaCallback,
  type MetaNetwork,
  type MetaProblem,
} from "@/components/connectors/meta/useMetaCallback";
import { useNetworks } from "@/contexts/NetworksContext";
import { connectsHere } from "@/lib/connectablePlatforms";

/**
 * `/accounts/{instagram,facebook}/callback`: Meta's answer spent once, then the
 * account picker, or what went wrong with the way on (try again, back).
 */
export function MetaCallbackView({ network }: { network: MetaNetwork }) {
  const intl = useIntl();
  const { state, busy, select, retry, leave } = useMetaCallback(network);
  const label = PLATFORM_CONNECT_CONFIG[network].label;
  const instagramLogin = connectsHere("instagram_standalone", useNetworks()?.networks);

  return (
    <StatusFrame>
      <div className="pa-status-box flex flex-col items-center gap-4 text-center">
        <PlatformBadge platform={network} size={40} />
        {state.kind === "problem" ? (
          <MetaProblemPanel
            problem={state.problem}
            label={label}
            busy={busy}
            onRetry={() => void retry()}
            onBack={leave}
          />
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
        <MetaAccountPicker
          network={network}
          candidates={state.candidates}
          emptyReason={state.emptyReason}
          busy={busy}
          onSubmit={(ids) => void select(ids)}
          onCancel={leave}
          onRetry={() => void retry()}
          onUseInstagramLogin={instagramLogin ? () => void retry("instagram_standalone") : undefined}
        />
      )}
    </StatusFrame>
  );
}

function MetaProblemPanel({
  problem,
  label,
  busy,
  onRetry,
  onBack,
}: {
  problem: MetaProblem;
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
        { id: "connectors.meta.problem.cancelled_body", defaultMessage: "{platform} wasn't connected." },
        values,
      );
      break;
    case "permissions_declined":
      title = intl.formatMessage({
        id: "connectors.meta.problem.permissions_title",
        defaultMessage: "Some permissions were not given",
      });
      body = intl.formatMessage(
        {
          id: "connectors.meta.problem.permissions_body",
          defaultMessage: "Postory needs every permission it asks for to connect {platform}. Try again and keep them all on.",
        },
        values,
      );
      break;
    case "state_invalid":
      title = intl.formatMessage({ id: "connectors.meta.problem.expired_title", defaultMessage: "This sign-in has expired" });
      body = intl.formatMessage({ id: "connectors.meta.problem.expired_body", defaultMessage: "Start the connection again." });
      break;
    case "not_professional":
      title = intl.formatMessage({
        id: "connectors.meta.problem.not_professional_title",
        defaultMessage: "Not a professional account",
      });
      body = intl.formatMessage({
        id: "connectors.meta.problem.not_professional_body",
        defaultMessage:
          "Switch your Instagram to a Business or Creator account in the Instagram app (Settings, Account type and tools), then try again.",
      });
      break;
    case "not_available":
      title = intl.formatMessage(
        { id: "connectors.meta.problem.not_available_title", defaultMessage: "{platform} isn't available yet" },
        values,
      );
      break;
    case "slot_limit":
      title = intl.formatMessage({ id: "connectors.meta.problem.paid_channel_title", defaultMessage: "All your channels are in use" });
      body = intl.formatMessage({
        id: "connectors.meta.problem.paid_channel_body",
        defaultMessage: "Disconnect one or get room for more on the Channels page, then try again.",
      });
      break;
    default:
      title = intl.formatMessage(
        { id: "connectors.meta.problem.failed_title", defaultMessage: "Couldn't connect {platform}" },
        values,
      );
      body = problem.detail || null;
  }
  const canRetry = problem.code !== "not_available";

  return (
    <div className="space-y-4" data-testid="meta-callback-problem" data-problem={problem.code}>
      <div className="space-y-1.5">
        <p className="text-base font-medium text-ink">{title}</p>
        {body && <p className="text-sm text-muted-foreground">{body}</p>}
        {problem.code === "permissions_declined" && problem.missing.length > 0 && (
          <p className="text-xs text-muted-foreground" data-testid="meta-missing-permissions">
            {intl.formatMessage({ id: "connectors.meta.problem.missing", defaultMessage: "Missing:" })}{" "}
            <span className="font-mono [overflow-wrap:anywhere]">{problem.missing.join(", ")}</span>
          </p>
        )}
      </div>
      <div className="flex flex-col-reverse justify-center gap-3 sm:flex-row">
        <Button variant="outline" className="h-11 sm:h-10" onClick={onBack} disabled={busy}>
          {intl.formatMessage({ id: "connectors.meta.back", defaultMessage: "Back" })}
        </Button>
        {canRetry && (
          <Button className="h-11 sm:h-10" onClick={onRetry} disabled={busy} data-testid="meta-callback-retry">
            {busy && <Loader2 className="mr-1.5 size-4 animate-spin" />}
            {intl.formatMessage({ id: "connectors.meta.try_again", defaultMessage: "Try again" })}
          </Button>
        )}
      </div>
    </div>
  );
}
