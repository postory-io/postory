"use client";

import { AlertCircle, AlertTriangle, Link2, Loader2, RefreshCw } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { ConnectorCardFlags } from "./ConnectorCardStatus";
import { localizedStageLabel, stagesForPlatform } from "./processingStages";
import type { ConnectorResponse } from "@/types/connector";

/**
 * What the card says when the account cannot be used right now: the problem
 * notice and bottom action for the three blocking states, the processing block,
 * and the Threads reply-scope notice.
 *
 * Split out of `ConnectorCard.tsx` — the card was 505 lines and the
 * data line had to go somewhere. Since 2026-09-13 a blocking state no longer
 * replaces the row list (`ConnectorCardAccountRows`): it adds a notice row on
 * top and swaps the bottom button, so a broken card keeps the healthy card's
 * shape.
 */

export function ReplyReconnectNotice({ onReconnect }: { onReconnect?: () => void }) {
  return (
    <div
      data-testid="reply-reconnect-notice"
      className="mb-4 rounded-md border border-wait/40 bg-wait/10 p-3 space-y-2"
    >
      <div className="flex items-start gap-2 text-sm text-wait-text">
        <AlertCircle className="size-4 mt-0.5 shrink-0" />
        <span>
          <FormattedMessage
            id="connectors.problem.reply_reconnect"
            defaultMessage="Reconnect your Threads channel to enable replies & multi-part thread posts."
          />
        </span>
      </div>
      <Button variant="outline" size="sm" onClick={onReconnect}>
        <Link2 className="size-4 mr-1.5" />
        <FormattedMessage
          id="connectors.card.reconnect"
          defaultMessage="Reconnect"
        />
      </Button>
    </div>
  );
}

export type ConnectorProblemKind = "suspended" | "token" | "analysis";

/**
 * The problem a non-processing card is in, or null when it has none. Order is
 * the badge chain's (`connectorCardFlags`): suspended outranks a dead token,
 * which outranks a failed analysis. Processing is not a problem here — it keeps
 * its own progress block instead of the rows.
 */
export function connectorProblemKind(
  flags: Pick<ConnectorCardFlags, "isSuspended" | "isProcessing" | "hasTokenError" | "isError">,
): ConnectorProblemKind | null {
  if (flags.isSuspended) return "suspended";
  if (flags.isProcessing) return null;
  if (flags.hasTokenError) return "token";
  if (flags.isError) return "analysis";
  return null;
}

/**
 * The problem as the row list's first row: the rows' own geometry (full-bleed,
 * `px-6 py-3`, 20 px leading icon) on the house warning tint —
 * `bg-wait/[0.07]` with `text-wait-text`, the pair
 * the data line already wears — or the destructive token for
 * a failed analysis, matching its `Error` badge. No new palette.
 */
export function ConnectorProblemNotice({
  kind,
  requiresReauth,
  lostReason,
  analysisIssue,
}: {
  kind: ConnectorProblemKind;
  requiresReauth: boolean;
  /** Telegram: why the bot lost the chat (`ConnectorResponse.lost_reason`). */
  lostReason?: ConnectorResponse["lost_reason"];
  /** A failed analysis's own words (`knownProcessingIssueText`), else the generic line. */
  analysisIssue?: string | null;
}) {
  const intl = useIntl();
  const isAnalysis = kind === "analysis";
  const Icon = isAnalysis ? AlertTriangle : AlertCircle;
  const message =
    kind === "suspended"
      ? intl.formatMessage({
          id: "connectors.problem.suspended_monthly",
          defaultMessage:
            "This channel is paused: it is past the ones you have included. Get more channels to bring it back, or disconnect another one.",
        })
      : kind === "token"
        ? requiresReauth
            ? intl.formatMessage({
                id: "connectors.problem.token_reauth",
                defaultMessage:
                  "X sign-in was upgraded to a more secure version. Reconnect your X channel to keep posting and scheduling.",
              })
            : lostReason === "bot_removed"
              ? intl.formatMessage({
                  id: "connectors.problem.telegram_bot_removed",
                  defaultMessage: "Postory's bot was removed from this chat. Reconnect to add it back.",
                })
            : lostReason === "bot_cannot_post"
              ? intl.formatMessage({
                  id: "connectors.problem.telegram_bot_cannot_post",
                  defaultMessage: "Postory's bot can no longer post in this chat. Give it the right to post again.",
                })
            : lostReason === "connector_not_admin"
              ? intl.formatMessage({
                  id: "connectors.problem.telegram_connector_not_admin",
                  defaultMessage: "Whoever connected this chat is no longer its admin. An admin must connect it again.",
                })
            : intl.formatMessage({
                id: "connectors.problem.token",
                defaultMessage:
                  "Your authorization is no longer valid. Please reconnect your channel to restore full functionality.",
              })
        : analysisIssue || intl.formatMessage({
            id: "connectors.problem.analysis",
            defaultMessage:
              "Something went wrong. Please try again or contact support.",
          });

  return (
    <div
      data-testid="connector-problem-notice"
      data-state={kind}
      className={cn(
        "flex w-full items-start gap-3 px-6 py-3",
        isAnalysis ? "bg-destructive/[0.07]" : "bg-wait/[0.07]",
      )}
    >
      <Icon
        aria-hidden
        className={cn(
          "mt-px size-5 shrink-0",
          isAnalysis ? "text-block-text" : "text-wait-text",
        )}
      />
      <span className="min-w-0 flex-1">
        <span
          className={cn(
            "block text-sm leading-snug",
            isAnalysis ? "text-block-text" : "text-wait-text",
          )}
        >
          {message}
        </span>
        {kind === "suspended" && (
          <span className="mt-0.5 block text-xs text-muted-foreground">
            <FormattedMessage
              id="connectors.problem.suspended_note_monthly"
              defaultMessage="Until then it can't be used or seen anywhere else in Postory; its scheduled posts wait."
            />
          </span>
        )}
      </span>
    </div>
  );
}

/**
 * The card's full-width bottom button in a problem state — where a healthy X
 * card has "Import data", which needs a working token. Disconnect is not here:
 * the ⋮ menu carries it in every state.
 */
export function ConnectorProblemAction({
  kind,
  onReconnect,
  onMoreChannels,
  onRetryAnalysis,
  isRetrying,
}: {
  kind: ConnectorProblemKind;
  onReconnect?: () => void;
  onMoreChannels: () => void;
  onRetryAnalysis?: () => void;
  isRetrying?: boolean;
}) {
  if (kind === "suspended") {
    return (
      <Button
        size="sm"
        className="w-full"
        data-testid="paused-more-channels"
        onClick={onMoreChannels}
      >
        <FormattedMessage
          id="connectors.problem.pay_channel"
          defaultMessage="Get more channels"
        />
      </Button>
    );
  }
  if (kind === "token") {
    return (
      <Button size="sm" className="w-full" onClick={onReconnect}>
        <Link2 className="size-4 mr-1.5" />
        <FormattedMessage
          id="connectors.card.reconnect"
          defaultMessage="Reconnect"
        />
      </Button>
    );
  }
  return (
    <Button
      size="sm"
      className="w-full"
      onClick={onRetryAnalysis}
      disabled={isRetrying}
    >
      {isRetrying ? (
        <Loader2 className="size-4 animate-spin mr-1.5" />
      ) : (
        <RefreshCw className="size-4 mr-1.5" />
      )}
      <FormattedMessage id="connectors.problem.retry" defaultMessage="Retry" />
    </Button>
  );
}

export function ProcessingState({
  connection,
  platformId,
}: {
  connection: ConnectorResponse;
  platformId: string;
}) {
  const intl = useIntl();
  const stages = stagesForPlatform(platformId);
  const currentIdx = connection.processing_stage
    ? stages.indexOf(connection.processing_stage as never)
    : -1;

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" />
        <span>
          {localizedStageLabel(intl, connection.processing_stage, {
            postsFetched: connection.posts_fetched_count,
            repliesFetched: connection.replies_fetched_count,
          })}
        </span>
      </div>
      <div className="flex gap-1">
        {stages.map((stage, i) => (
          <div
            key={stage}
            className={`h-1 flex-1 transition-colors duration-500 ${
              i <= currentIdx ? "bg-accent" : "bg-muted"
            }`}
          />
        ))}
      </div>
    </div>
  );
}
