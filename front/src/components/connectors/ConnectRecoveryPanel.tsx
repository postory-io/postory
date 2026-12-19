"use client";

import { useIntl } from "react-intl";
import { Button } from "@/components/ui/button";
import { BrowserHandoffPanel } from "@/components/connectors/BrowserHandoffPanel";
import { ConnectStalledHelp } from "@/components/connectors/ConnectStalledHelp";
import type {
  ConnectKey,
  PlatformConnectConfig,
} from "@/components/connectors/platformConnectConfig";
import { connectKeyPlatform } from "@/lib/connectablePlatforms";
import { isBrowserHandoffPlatform } from "@/services/auth";
import type { InAppBrowserInfo } from "@/lib/inAppBrowser";
import type { ConnectPhase } from "@/components/connectors/usePlatformConnect";

interface ConnectRecoveryPanelProps {
  /** The tile the drawer connects (Instagram's two ways are one network). */
  platform: ConnectKey;
  config: PlatformConnectConfig;
  phase: ConnectPhase;
  entryPoint?: string;
  browserInfo: InAppBrowserInfo | null;
  /**
   * The stalled attempt's live authorize URL when the provider's Android app
   * claimed the page (X, Threads): the panel's app-opened mode (Try again, the
   * secure handoff by link or QR, Continue in Chrome while its flag is on)
   * while the drawer keeps polling. The URL itself is never shown.
   */
  appOpenedUrl?: string | null;
  /** A fresh attempt in this browser, past the in-app-browser check. */
  onRetry: () => void;
  onProviderLogin: () => void;
}

/**
 * The connect drawer's way out: an in-app browser detected before OAuth
 * (`handoff`), or an authorization that never came back (`stalled`). A stall
 * in an in-app browser keeps the handoff, on Android the app-opened mode; in a
 * regular browser the provider refused the sign-in, so the steps that clear it.
 * Renders nothing in any other phase.
 */
export function ConnectRecoveryPanel({
  platform,
  config,
  phase,
  entryPoint,
  browserInfo,
  appOpenedUrl,
  onRetry,
  onProviderLogin,
}: ConnectRecoveryPanelProps) {
  const intl = useIntl();
  // Whose page the user signs in on: Facebook for Instagram via Facebook.
  const providerLabel = config.authorizeOn ?? config.label;
  const providerLogin = intl.formatMessage(
    { id: "connectors.stalled.provider_login", defaultMessage: "Sign in to {platform} first" },
    { platform: providerLabel },
  );
  if (phase !== "stalled" && phase !== "handoff") return null;
  const network = connectKeyPlatform(platform);
  // The secure handoff carries only the networks the backend knows for it.
  const handoffPlatform = isBrowserHandoffPlatform(network) ? network : null;

  if (phase === "stalled" && ((!browserInfo && !appOpenedUrl) || !handoffPlatform)) {
    return (
      <div data-testid="platform-connect-stalled">
        <ConnectStalledHelp
          platform={network}
          platformLabel={providerLabel}
          entryPoint={entryPoint}
          onRetry={onRetry}
          onProviderLogin={onProviderLogin}
        />
      </div>
    );
  }

  if (!handoffPlatform) return null;
  return (
    <div data-testid={phase === "stalled" ? "platform-connect-stalled" : undefined}>
      <BrowserHandoffPanel
        platform={handoffPlatform}
        platformLabel={config.label}
        surface={entryPoint === "welcome" ? "welcome" : "accounts"}
        entryPoint={entryPoint}
        browser={browserInfo}
        onTryHere={onRetry}
        appOpened={phase === "stalled" && appOpenedUrl ? { authUrl: appOpenedUrl } : undefined}
      />
      {/* Not in the app-opened mode: the provider's own login page is exactly
          what its app claims, so the button would reopen the app. */}
      {phase === "stalled" && !appOpenedUrl && (
        <Button size="sm" variant="ghost" className="mt-2" onClick={onProviderLogin}>
          {providerLogin}
        </Button>
      )}
    </div>
  );
}
