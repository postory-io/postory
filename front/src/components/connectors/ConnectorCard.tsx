"use client";

import { useState } from "react";
import { FormattedMessage, useIntl } from "react-intl";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import {
  Loader2,
  MoreVertical,
  RefreshCw,
  X,
  Link2,
  AlertCircle,
  Cloud,
  ExternalLink,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  ResponsiveDropdown,
  ResponsiveDropdownTrigger,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
} from "@/components/ui/responsive-dropdown";
import { ChannelMediaRules } from "./ChannelMediaRules";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { VerifiedBadge } from "@/components/ui/verified-badge";
import { useMoreChannels } from "@/components/billing/plans/useMoreChannels";
import { useNetworks } from "@/contexts/NetworksContext";
import { canRetryAnalysis } from "@/lib/accountDataPlatforms";
import { accountLabel } from "@/lib/platformNames";
import { ConnectorDisconnectDialog } from "./ConnectorDisconnectDialog";
import { ConnectorCardAccountRows } from "./ConnectorCardAccountRows";
import { knownProcessingIssueText, processingIssueText } from "./processingIssue";
import {
  connectorCardFlags,
  ConnectorStatusBadge,
} from "./ConnectorCardStatus";
import {
  connectorProblemKind,
  ConnectorProblemAction,
  ConnectorProblemNotice,
  ProcessingState,
  ReplyReconnectNotice,
} from "./ConnectorCardProblemStates";
import type { ConnectorResponse } from "@/types/connector";

interface PlatformInfo {
  id: string;
  name: string;
  iconSlug: string;
  titleSuffix?: string;
  description?: string;
}

interface ConnectorCardProps {
  platform: PlatformInfo;
  connection: ConnectorResponse;
  onDisconnect: () => void;
  isDisconnecting: boolean;
  onRetryAnalysis?: () => void;
  isRetrying?: boolean;
  onReconnect?: () => void;
  justCompleted?: boolean;
}

/**
 * One connected account.
 *
 * The body is a divided list of rows — leading icon, title, description, the
 * whole row a click target — rather than a prose paragraph and a button bar.
 * One structure for every platform; only WHICH rows appear varies, and that
 * branching lives in `ConnectorCardAccountRows.tsx`, none of it in
 * `ConnectorCardRows.tsx`.
 *
 * A problem state (suspended, dead token, failed analysis) keeps the rows: it
 * adds a notice row on top of the list and swaps the bottom "Import data" for
 * its own fix — the saved data and AI profile stay reachable while the token is
 * dead. `processing` adds its progress block ABOVE the same list and renders
 * the rows inert — it no longer replaces them. Account data state never reaches
 * the header badge — see `ConnectorCardStatus`.
 */
export function ConnectorCard({
  platform,
  connection,
  onDisconnect,
  isDisconnecting,
  onRetryAnalysis,
  isRetrying,
  onReconnect,
  justCompleted,
}: ConnectorCardProps) {
  const intl = useIntl();
  const [showDisconnectDialog, setShowDisconnectDialog] = useState(false);
  const openMoreChannels = useMoreChannels();
  const flags = connectorCardFlags(connection);
  // A Telegram chat with no @username is named by its title.
  const hasIdentity = Boolean(connection.platform_username || connection.platform_display_name);
  const displayName = hasIdentity ? accountLabel(connection) : platform.name;
  const isX = platform.id === "x";
  // The handle's prefix is the network catalog's.
  useNetworks();
  const problem = connectorProblemKind(flags);
  const canReconnect = !connection.manage_url && !flags.isSuspended;

  return (
    <Card
      className={justCompleted ? "animate-glow-green" : ""}
      data-testid="connector-card"
      data-platform={platform.id}
      data-connection-id={connection.id}
    >
      <CardHeader className="grid-cols-[minmax(0,1fr)]">
        <div className="flex min-w-0 items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <PlatformBadge platform={platform.iconSlug} size={20} />
            <CardTitle className="truncate text-base pointer-coarse:whitespace-normal pointer-coarse:leading-tight">
              {platform.name}
              {platform.titleSuffix && ` ${platform.titleSuffix}`}
            </CardTitle>
          </div>
          {/* Badge and menu together, top right. The menu is here in every
              state — a card stuck in `processing` or `error` used to have no
              route to Disconnect at all, because the menu lived in the branch
              those states replace. */}
          <div className="flex shrink-0 items-center gap-1">
            <ConnectorStatusBadge state={flags.statusState} />
            <ResponsiveDropdown>
              <ResponsiveDropdownTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  className="text-muted-foreground hover:text-foreground size-10 sm:size-8"
                  data-testid="connector-menu"
                  aria-label={intl.formatMessage(
                    {
                      id: "connectors.card.manage",
                      defaultMessage: "Manage {name}",
                    },
                    { name: displayName },
                  )}
                >
                  <MoreVertical className="size-4" />
                </Button>
              </ResponsiveDropdownTrigger>
              <ResponsiveDropdownContent align="end">
                {/* X refreshes from its Data page ("Refresh now");
                    `retryXAnalysis` survives only as the welcome wizard's
                    retry. A network with no analysis has none to run again. */}
                {connection.manage_url && (
                  <ResponsiveDropdownItem
                    onClick={() => window.open(connection.manage_url ?? "", "_blank", "noopener,noreferrer")}
                  >
                    <span className="flex items-center gap-2">
                      <ExternalLink className="size-4" />
                      <FormattedMessage id="cloud_link.card.manage" defaultMessage="Manage on Postory Cloud" />
                    </span>
                  </ResponsiveDropdownItem>
                )}
                {!connection.manage_url && !isX && canRetryAnalysis(platform.id) && (
                  <ResponsiveDropdownItem
                    onClick={onRetryAnalysis}
                    disabled={isRetrying}
                  >
                    <span className="flex items-center gap-2">
                      {isRetrying ? (
                        <Loader2 className="size-4 animate-spin" />
                      ) : (
                        <RefreshCw className="size-4" />
                      )}
                      <FormattedMessage
                        id="connectors.card.refresh_data"
                        defaultMessage="Refresh Data"
                      />
                    </span>
                  </ResponsiveDropdownItem>
                )}
                {/* A paused (unpaid) account cannot be reconnected at all —
                    `SuspendedState` says so and offers the channel payment
                    instead. Offering it here would be a dead end. */}
                {canReconnect && (
                  <ResponsiveDropdownItem
                    onClick={onReconnect}
                  >
                    <span className="flex items-center gap-2">
                      <Link2 className="size-4" />
                      <FormattedMessage
                        id="connectors.card.reconnect"
                        defaultMessage="Reconnect"
                      />
                    </span>
                  </ResponsiveDropdownItem>
                )}
                {!connection.manage_url && <ResponsiveDropdownItem
                  onClick={() => setShowDisconnectDialog(true)}
                  disabled={isDisconnecting}
                  className="text-block-text focus:text-block-text"
                >
                  <span className="flex items-center gap-2">
                    {isDisconnecting ? (
                      <Loader2 className="size-4 animate-spin" />
                    ) : (
                      <X className="size-4 text-block-text" />
                    )}
                    <FormattedMessage
                      id="connectors.disconnect.confirm"
                      defaultMessage="Disconnect"
                    />
                  </span>
                </ResponsiveDropdownItem>}
              </ResponsiveDropdownContent>
            </ResponsiveDropdown>
          </div>
        </div>
        {hasIdentity && (
          <div className="flex min-w-0 items-center gap-2 pt-1">
            <PlatformAvatar
              platform={connection.platform}
              avatarUrl={connection.platform_avatar_url}
              username={connection.platform_username}
              displayName={connection.platform_display_name}
              size={40}
            />
            <div className="min-w-0 flex-1">
              <p className="truncate text-base font-semibold">
                {connection.platform_display_name ||
                  connection.platform_username}
              </p>
              {/* A long handle (`@name.bsky.social`) truncates rather than
                  pushing past a narrow card; the badge stays visible. */}
              {connection.platform_username && (
                <p className="flex min-w-0 items-center gap-1 text-sm text-muted-foreground">
                  <span className="ltr-run truncate">{accountLabel(connection)}</span>
                  <VerifiedBadge type={connection.verified_type} />
                </p>
              )}
            </div>
          </div>
        )}
        {connection.manage_url && (
          <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <Cloud className="size-3.5 shrink-0" aria-hidden />
            <FormattedMessage id="cloud_link.card.held" defaultMessage="Connected on Postory Cloud, which publishes to it" />
          </p>
        )}
        {platform.description && (
          <CardDescription className="text-xs text-muted-foreground/70">
            {platform.description}
          </CardDescription>
        )}
        <ChannelMediaRules platform={platform.id} />
      </CardHeader>
      <CardContent>
        {flags.needsReplyReconnect && (
          <ReplyReconnectNotice onReconnect={onReconnect} />
        )}
        {problem === null && flags.isProcessing ? (
          // Setup keeps the row list too. It used to REPLACE it, so a brand-new
          // account had no "Account data" row at all for the minutes the first
          // analysis runs — the one state in which a user is most likely to go
          // looking for it. The rows are inert until setup finishes and say so.
          <div className="space-y-4">
            <ProcessingState connection={connection} platformId={platform.id} />
            <ConnectorCardAccountRows
              platformId={platform.id}
              connectionId={connection.id}
              summary={connection.data_summary}
              onCloud={Boolean(connection.manage_url)}
              setupPending
            />
          </div>
        ) : (
          <div className="space-y-4">
            {problem === null && flags.hasFreshnessWarning && (
              <div className="flex items-start gap-2 text-sm text-wait-text">
                <AlertCircle className="size-4 mt-0.5 shrink-0" />
                <span>{processingIssueText(intl, connection)}</span>
              </div>
            )}
            <ConnectorCardAccountRows
              platformId={platform.id}
              connectionId={connection.id}
              summary={connection.data_summary}
              onCloud={Boolean(connection.manage_url)}
              paused={flags.isSuspended}
              notice={
                problem && (
                  <ConnectorProblemNotice
                    kind={problem}
                    requiresReauth={flags.requiresReauth}
                    lostReason={connection.lost_reason}
                    analysisIssue={
                      problem === "analysis" ? knownProcessingIssueText(intl, connection) : null
                    }
                  />
                )
              }
            />
            {problem && (
              <ConnectorProblemAction
                kind={problem}
                onReconnect={onReconnect}
                onMoreChannels={() => void openMoreChannels()}
                onRetryAnalysis={onRetryAnalysis}
                isRetrying={isRetrying}
              />
            )}
          </div>
        )}
      </CardContent>
      <ConnectorDisconnectDialog
        displayName={displayName}
        platform={platform.id}
        canReconnect={canReconnect}
        connectionId={connection.id}
        onDisconnect={onDisconnect}
        pending={isDisconnecting}
        open={showDisconnectDialog}
        onOpenChange={setShowDisconnectDialog}
      />
    </Card>
  );
}
