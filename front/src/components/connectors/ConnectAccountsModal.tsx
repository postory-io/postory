"use client";

import { useCallback, useRef, useState } from "react";
import { useRouter } from "next/navigation";

import { AddChannelDialog } from "@/components/connectors/AddChannelDialog";
import { PlatformConnectModal } from "@/components/connectors/PlatformConnectModal";
import type { ConnectKey, PlatformId } from "@/components/connectors/platformConnectConfig";
import { usePlanGatedOpen } from "@/components/connectors/usePlanGatedOpen";
import { useOfferedConnectKeys } from "@/components/connectors/useOfferedConnectKeys";
import { connectKeyPlatform } from "@/lib/connectablePlatforms";

interface ConnectAccountsModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConnected?: () => void;
  /** The picker's heading where it opens from; else "Add channel". */
  title?: string;
  /** After a connect, open Settings → Channels (where its import runs); the Calendar stays put. */
  goToChannels?: boolean;
  entryPoint?: string;
  /**
   * Open straight at this platform's permission drawer (Home's platform
   * tiles). The picker is not rendered at all in this mode — its overlay would
   * sit over the drawer — so Cancel or close closes everything.
   */
  initialPlatform?: ConnectKey;
  /** Only these platforms are offered (an onboarding track that counts some only); omitted = all. */
  platforms?: readonly PlatformId[];
}

/**
 * Connect a channel from anywhere outside Settings → Channels: the one picker, `AddChannelDialog` (
 * "…"), then that network's permission drawer.
 */
export function ConnectAccountsModal({
  open: asked,
  onOpenChange,
  onConnected,
  title,
  goToChannels = true,
  entryPoint,
  initialPlatform,
  platforms,
}: ConnectAccountsModalProps) {
  const router = useRouter();
  const open = usePlanGatedOpen(asked, onOpenChange);
  const offeredKeys = useOfferedConnectKeys();
  const offered = platforms
    ? offeredKeys.filter((key) => platforms.includes(connectKeyPlatform(key)))
    : offeredKeys;
  // Which platform's permission drawer is open: what access we request and why, before OAuth. The drawer owns
  // the redirect, the OAuth callback and the connect call; closing it closes the flow.
  const [permissionPlatform, setPermissionPlatform] = useState<ConnectKey | null>(null);
  const picked = useRef<ConnectKey | null>(null);
  const drawer = initialPlatform ?? permissionPlatform;

  const close = useCallback(() => {
    setPermissionPlatform(null);
    onOpenChange(false);
  }, [onOpenChange]);

  const handleConnected = useCallback(() => {
    // social_account_connected is fired server-side from POST /accounts/{platform}/callback.
    close();
    onConnected?.();
    if (goToChannels) router.push("/settings/channels");
  }, [close, onConnected, goToChannels, router]);

  return (
    <>
      {/* The picker hides while a drawer is open (its overlay would sit over the drawer). */}
      <AddChannelDialog
        open={open && drawer == null}
        // A pick closes the picker too (Settings' own use): only a close with no pick ends the flow.
        onOpenChange={(next) => { if (!next && picked.current == null) close(); picked.current = null; }}
        keys={offered}
        title={title}
        onPick={(key) => { picked.current = key; setPermissionPlatform(key); }}
      />
      {open && drawer != null && (
        <PlatformConnectModal
          platform={drawer}
          open
          onOpenChange={(o) => { if (!o) close(); }}
          entryPoint={entryPoint}
          onConnected={handleConnected}
        />
      )}
    </>
  );
}
