"use client";

import { useContext, useId } from "react";
import { useIntl } from "react-intl";
import { Loader2, ExternalLink } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PlatformBadge } from "@/components/ui/platform-badge";
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import type { ConnectKey } from "@/components/connectors/platformConnectConfig";
import { connectKeyPlatform } from "@/lib/connectablePlatforms";
import { CloudConnectModal } from "@/components/cloudLink/CloudConnectModal";
import { useNetworks } from "@/contexts/NetworksContext";
import { ConnectPermissionsList } from "@/components/connectors/ConnectPermissionsList";
import { ConnectRecoveryPanel } from "@/components/connectors/ConnectRecoveryPanel";
import { usePlanGatedOpen } from "@/components/connectors/usePlanGatedOpen";
import { usePlatformConnect } from "@/components/connectors/usePlatformConnect";
import { ThreadsPhoneSignInNote } from "@/components/connectors/ThreadsPhoneSignInNote";
import { reconnectLine, reconnectTitle } from "@/components/connectors/reconnectText";
import { TelegramConnectModal } from "@/components/connectors/TelegramConnectModal";
import type { ConnectorResponse } from "@/types/connector";
import { AuthContext } from "@/contexts/AuthContext";

/** 44 px targets on phones: `h-11` replaces the default size's `h-10` through
 *  tailwind-merge, `sm:h-10` restores it (as `BrowserHandoffPanel`'s panel buttons). */
const ROW_BUTTON = "h-11 sm:h-10";

/** Google's sign-in button for a Google consent (developers.google.com/identity/branding-guidelines):
 *  the standard "G" on Google's neutral fill — light #FFFFFF, #747775 stroke, #1F1F1F text;
 *  dark #131314, #8E918F stroke, #E3E3E3 text — never the app's accent. */
const GOOGLE_BUTTON =
  "gap-2.5 border-[#747775] bg-white font-medium text-[#1F1F1F] hover:bg-[#F8F9FA] hover:text-[#1F1F1F] " +
  "dark:border-[#8E918F] dark:bg-[#131314] dark:text-[#E3E3E3] dark:hover:bg-[#202124] dark:hover:text-[#E3E3E3]";

interface PlatformConnectModalProps {
  /** The tile connected: a network, or Instagram's second way in. */
  platform: ConnectKey;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConnected?: (connection: ConnectorResponse) => void;
  entryPoint?: string;
  /** The handle field's start: a reconnect's account (`reconnectHandle`). */
  initialHandle?: string;
  /** A reconnect's account held by Postory Cloud: the page there (`ConnectorResponse.manage_url`). */
  manageUrl?: string | null;
  /** The channel being reconnected: the drawer names it and says to choose the same one. */
  reconnecting?: ReconnectedChannel | null;
}

export type ReconnectedChannel = Pick<ConnectorResponse, "platform" | "platform_username" | "platform_display_name">;

/**
 * The connect drawer for every social platform. Telegram has no OAuth (its bot
 * is added to a chat): `TelegramConnectModal`. Every other one shows the access
 * we request (and why), then drives the OAuth popup + callback for the given
 * `platform` through `usePlatformConnect`. Per-platform copy and connect logic
 * live in `platformConnectConfig`.
 */
export function PlatformConnectModal({ open: asked, manageUrl, ...rest }: PlatformConnectModalProps) {
  const open = usePlanGatedOpen(asked, rest.onOpenChange);
  // A network this copy has no app for is connected on the linked Postory Cloud account.
  const connectPage = useNetworks()?.networks.find((n) => n.platform === connectKeyPlatform(rest.platform))?.connect_page;
  const page = manageUrl ?? (connectPage && `${connectPage}?connect=${rest.platform}`);
  if (page) {
    const { platform, onOpenChange, onConnected } = rest;
    return <CloudConnectModal platform={platform} page={page} open={open} onOpenChange={onOpenChange} onConnected={onConnected} />;
  }
  const props = { ...rest, open };
  if (props.platform === "telegram") {
    const { onOpenChange, onConnected, entryPoint, reconnecting } = props;
    // Mounted while open: each open asks for a fresh connect token.
    return open ? <TelegramConnectModal open onOpenChange={onOpenChange} onConnected={onConnected} entryPoint={entryPoint} reconnecting={reconnecting} /> : null;
  }
  return <OAuthConnectModal {...props} />;
}

function OAuthConnectModal({
  platform,
  open,
  onOpenChange,
  onConnected,
  entryPoint,
  initialHandle,
  reconnecting,
}: PlatformConnectModalProps) {
  const {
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
  } = usePlatformConnect({ platform, open, onOpenChange, onConnected, entryPoint, initialHandle });
  const handleInputId = useId();
  const intl = useIntl();
  // A permission still in the platform's review is asked only of admins and
  // app reviewers (back registry.preview_access): list it only to them.
  const viewer = useContext(AuthContext)?.user;
  const previewAccess = Boolean(viewer?.is_admin || viewer?.is_app_reviewer);

  return (
    <ResponsiveModal open={open} onOpenChange={handleOpenChange}>
      <ResponsiveModalContent data-testid="platform-connect-modal" data-platform={platform}>
        <ResponsiveModalHeader>
          <ResponsiveModalTitle>
            <span className="inline-flex items-center gap-2">
              <PlatformBadge platform={connectKeyPlatform(platform)} size={24} />
              {reconnecting ? reconnectTitle(intl, reconnecting) : intl.formatMessage(config.title)}
            </span>
          </ResponsiveModalTitle>
          <ResponsiveModalDescription className="text-sm text-muted-foreground">
            {reconnecting ? reconnectLine(intl, reconnecting) : intl.formatMessage(config.description)}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>

        <div className="space-y-4 mt-4">
          {config.hint && (
            <p className="text-xs text-muted-foreground" data-testid="platform-connect-hint">
              {intl.formatMessage(config.hint)}
            </p>
          )}
          <ConnectPermissionsList
            platformLabel={config.authorizeOn ?? config.label}
            permissions={config.permissions.filter((p) => !p.previewOnly || previewAccess)}
          />
          {config.handleField && (
            <div className="space-y-1.5">
              <Label htmlFor={handleInputId}>{intl.formatMessage(config.handleField.label)}</Label>
              <Input
                id={handleInputId}
                value={handle}
                onChange={(e) => setHandle(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !isLoading) handleConnect();
                }}
                placeholder={config.handleField.placeholder}
                inputMode="url"
                enterKeyHint="go"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                disabled={isLoading}
              />
              <p className="text-xs text-muted-foreground">
                {intl.formatMessage(config.handleField.helper)}
              </p>
            </div>
          )}
          <ConnectRecoveryPanel
            platform={platform}
            config={config}
            phase={phase}
            entryPoint={entryPoint}
            browserInfo={browserInfo}
            appOpenedUrl={appOpenedUrl}
            onRetry={() => void handleConnect(true)}
            onProviderLogin={openProviderLogin}
          />
          {/* Every entry point, /welcome's included: its Threads tile opens this drawer. */}
          {platform === "threads" && (phase === "idle" || phase === "connecting") && <ThreadsPhoneSignInNote />}
          {/* X keeps "Authorize app" disabled until "I trust this app" is ticked. */}
          {platform === "x" && (phase === "idle" || phase === "connecting") && (
            <p className="text-xs text-muted-foreground" data-testid="x-trust-hint">
              {intl.formatMessage({
                id: "connectors.drawer.x_trust_hint",
                defaultMessage: "On X, tick “I trust this app” to enable Authorize.",
              })}
            </p>
          )}
          {config.LegalNote && <config.LegalNote />}
          <div className="flex flex-col-reverse gap-3 pt-2 sm:flex-row sm:flex-wrap-reverse sm:justify-end">
            <Button
              variant="outline"
              className={ROW_BUTTON}
              onClick={() => handleOpenChange(false)}
            >
              {intl.formatMessage({ id: "connectors.drawer.cancel", defaultMessage: "Cancel" })}
            </Button>
            {phase !== "stalled" && phase !== "handoff" && (config.signInBrand === "google" ? (
              <Button
                variant="outline"
                className={cn(ROW_BUTTON, GOOGLE_BUTTON)}
                onClick={() => void handleConnect()}
                disabled={isLoading}
                data-testid="platform-connect-submit"
                data-brand="google"
              >
                {isLoading ? (
                  <Loader2 className="size-[18px] animate-spin" />
                ) : (
                  <img src="/icons/google-color.svg" alt="" className="size-[18px]" />
                )}
                {intl.formatMessage(config.connectLabel)}
              </Button>
            ) : (
              <Button
                className={ROW_BUTTON}
                onClick={() => void handleConnect()}
                disabled={isLoading}
                data-testid="platform-connect-submit"
              >
                {isLoading ? (
                  <Loader2 className="size-4 animate-spin mr-1.5" />
                ) : (
                  <ExternalLink className="size-4 mr-1.5" />
                )}
                {intl.formatMessage(config.connectLabel)}
              </Button>
            ))}
          </div>
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  );
}
