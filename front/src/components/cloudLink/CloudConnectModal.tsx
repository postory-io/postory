"use client";

import { useState } from "react";
import { ExternalLink, Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { useCloudAccountReady } from "@/components/cloudLink/useCloudAccountReady";
import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig";
import { Button } from "@/components/ui/button";
import { PlatformBadge } from "@/components/ui/platform-badge";
import {
  ResponsiveModal, ResponsiveModalContent, ResponsiveModalDescription, ResponsiveModalHeader, ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import { connectKeyPlatform, type ConnectKey } from "@/lib/connectablePlatforms";
import type { ConnectorResponse } from "@/types/connector";

/**
 * Connecting (or reconnecting) an account this copy has no network app for: it is done on Postory Cloud, in
 * another tab, and the account shows here as soon as the cloud has it.
 */
export function CloudConnectModal({ platform, page, open, onOpenChange, onConnected }: {
  platform: ConnectKey;
  /** The cloud's page where it is done. */
  page: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConnected?: (connection: ConnectorResponse) => void;
}) {
  const intl = useIntl();
  const [waiting, setWaiting] = useState(false);
  const network = connectKeyPlatform(platform);
  const name = PLATFORM_CONNECT_CONFIG[platform].label;

  useCloudAccountReady(network, open && waiting, (account) => {
    setWaiting(false);
    onConnected?.(account);
    onOpenChange(false);
  });

  return (
    <ResponsiveModal open={open} onOpenChange={onOpenChange}>
      <ResponsiveModalContent data-testid="cloud-connect-modal" data-platform={platform}>
        <ResponsiveModalHeader>
          <ResponsiveModalTitle>
            <span className="inline-flex items-center gap-2">
              <PlatformBadge platform={network} size={24} />
              {intl.formatMessage({ id: "cloud_link.connect.title", defaultMessage: "Connect {network} on Postory Cloud" }, { network: name })}
            </span>
          </ResponsiveModalTitle>
          <ResponsiveModalDescription className="text-sm text-muted-foreground">
            {intl.formatMessage({
              id: "cloud_link.connect.about",
              defaultMessage: "The account is connected to your Postory Cloud account, which publishes your posts to it. You plan and write them here.",
            })}
          </ResponsiveModalDescription>
        </ResponsiveModalHeader>
        {waiting && (
          <p className="mt-4 flex items-start gap-2 text-sm" role="status">
            <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin" aria-hidden />
            {intl.formatMessage({
              id: "cloud_link.connect.waiting",
              defaultMessage: "Finish in the other tab, then come back here. The account appears on its own.",
            })}
          </p>
        )}
        <div className="mt-4 flex flex-col-reverse gap-3 pt-2 sm:flex-row sm:justify-end">
          <Button variant="outline" className="h-11 sm:h-10" onClick={() => onOpenChange(false)}>
            {intl.formatMessage({ id: "connectors.drawer.cancel", defaultMessage: "Cancel" })}
          </Button>
          <Button asChild className="h-11 sm:h-10">
            <a href={page} target="_blank" rel="noopener noreferrer" onClick={() => setWaiting(true)} data-testid="cloud-connect-open">
              <ExternalLink className="mr-1.5 size-4" aria-hidden />
              {intl.formatMessage({ id: "cloud_link.open", defaultMessage: "Open Postory Cloud" })}
            </a>
          </Button>
        </div>
      </ResponsiveModalContent>
    </ResponsiveModal>
  );
}
