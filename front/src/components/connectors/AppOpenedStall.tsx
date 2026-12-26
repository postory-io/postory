"use client";

import { useState } from "react";
import { Check, Copy, ExternalLink, Loader2, QrCode, Smartphone } from "lucide-react";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { HandoffQrCode } from "@/components/connectors/HandoffQrCode";
import { NO_CAPTURE, PANEL_BUTTON, PANEL_BUTTON_WRAP } from "@/components/connectors/handoffStyles";
import { useSecureHandoff, type SecureHandoff } from "@/components/connectors/useSecureHandoff";
import {
  androidChromeIntentEnabled,
  chromeIntentUrl,
  isAndroidChrome,
} from "@/lib/oauthLaunch";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/api";
import type { BrowserHandoffPlatform, BrowserHandoffSurface } from "@/types/auth";

/** The handoff's lifetime before one is minted (the backend's 10 minutes). */
const DEFAULT_HANDOFF_SECONDS = 600;

/**
 * "X opened its app instead of the sign-in page". Continue in Chrome is the
 * Chrome intent for the live authorize URL, as a real link, so the navigation
 * carries this tap's gesture — offered only in Chrome itself and only while
 * its flag is on (0 % since 2026-10-14). The caller keeps
 * polling for the connection underneath.
 *
 * The raw authorize URL is never shown or copied: passed
 * around, it would let whoever opens it finish the connect into this session.
 * The way to another browser or device is the secure browser handoff instead —
 * a one-time sign-in link minted on ask (`useSecureHandoff`), copied for
 * another browser on this phone or shown as a QR code for another device; it
 * lands on this surface's connect drawer, and the callback stays bound to the
 * session it signs in. On Android also how to stop the app claiming the link
 * (Open by default → off) with Try again (`onTryHere`: a fresh attempt).
 */
export function AppOpenedStall({
  platform,
  platformLabel,
  surface,
  onTryHere,
  authUrl,
  track,
}: {
  platform: BrowserHandoffPlatform;
  platformLabel: string;
  surface: BrowserHandoffSurface;
  onTryHere?: () => void;
  authUrl: string;
  track: (event: string, extra?: Record<string, unknown>) => void;
}) {
  const intl = useIntl();
  const { handoff, mint } = useSecureHandoff(surface, platform, track);
  const [busy, setBusy] = useState<"copy" | "qr" | null>(null);
  const [copied, setCopied] = useState(false);
  const [copyBlocked, setCopyBlocked] = useState(false);
  const [mintFailed, setMintFailed] = useState(false);
  const [showQr, setShowQr] = useState(false);
  // Rendered only after a client-side stall, never on the server. The same
  // kill switch as the launch: with the flag off there is no intent anywhere.
  const intent =
    isAndroidChrome(navigator.userAgent) && androidChromeIntentEnabled()
      ? chromeIntentUrl(authUrl)
      : null;
  const openByDefaultTip = Boolean(onTryHere) && /android/i.test(navigator.userAgent);
  const values = { platform: platformLabel };
  const minutes = Math.max(1, Math.round((handoff?.expiresIn ?? DEFAULT_HANDOFF_SECONDS) / 60));

  /** The handoff, or null after reporting why it could not be minted. */
  const mintOrReport = async (via: "copy" | "qr"): Promise<SecureHandoff | null> => {
    try {
      return await mint(via);
    } catch (err) {
      setMintFailed(true);
      track("oauth_browser_handoff_failed", { reason: "create_link", via });
      if (!(err instanceof ApiError)) console.error("Could not create browser handoff:", err);
      return null;
    }
  };

  const copySecureLink = async () => {
    track("oauth_connect_recovery", { action: "copy_secure_link" });
    setBusy("copy");
    setMintFailed(false);
    setCopied(false);
    setCopyBlocked(false);
    const link = await mintOrReport("copy");
    if (link) {
      try {
        if (!navigator.clipboard?.writeText) throw new Error("clipboard_unavailable");
        await navigator.clipboard.writeText(link.url);
        setCopied(true);
        track("oauth_browser_handoff_copied");
      } catch {
        // The read-only field below is the manual fallback.
        setCopyBlocked(true);
        track("oauth_browser_handoff_failed", { reason: "clipboard", via: "copy" });
      }
    }
    setBusy(null);
  };

  const revealQr = async () => {
    track("oauth_connect_recovery", { action: "handoff_qr" });
    setBusy("qr");
    setMintFailed(false);
    if (await mintOrReport("qr")) setShowQr(true);
    setBusy(null);
  };

  return (
    <div
      className="space-y-3 rounded-lg border border-wait/40 bg-wait/5 p-3"
      data-testid="browser-handoff-panel"
      data-mode="app-opened"
    >
      <p className="flex items-center gap-2 text-sm font-medium">
        <Smartphone className="size-4 shrink-0 text-wait-text" />
        {intl.formatMessage(
          {
            id: "connectors.handoff.app_opened_title",
            defaultMessage: "{platform} opened its app instead of the sign-in page",
          },
          values,
        )}
      </p>
      <p className="text-xs text-muted-foreground">
        {intl.formatMessage(
          {
            id: "connectors.handoff.app_opened_body",
            defaultMessage:
              "Sign in to {platform} on the web instead. We’ll finish connecting here as soon as it sends you back.",
          },
          values,
        )}
      </p>
      <div className="flex flex-wrap gap-2">
        {intent && (
          <Button
            size="sm"
            asChild
            className={cn(PANEL_BUTTON_WRAP, NO_CAPTURE)}
            data-testid="handoff-continue-in-chrome"
          >
            <a
              href={intent}
              onClick={() => track("oauth_connect_recovery", { action: "continue_in_chrome" })}
            >
              <ExternalLink className="mr-1.5 size-4" />
              {intl.formatMessage({
                id: "connectors.handoff.continue_in_chrome",
                defaultMessage: "Continue in Chrome",
              })}
            </a>
          </Button>
        )}
        <Button
          size="sm"
          variant={intent ? "outline" : "default"}
          className={PANEL_BUTTON_WRAP}
          onClick={() => void copySecureLink()}
          disabled={busy !== null}
          data-testid="handoff-copy-secure-link"
        >
          {busy === "copy" ? (
            <Loader2 className="mr-1.5 size-4 animate-spin" />
          ) : copied ? (
            <Check className="mr-1.5 size-4" />
          ) : (
            <Copy className="mr-1.5 size-4" />
          )}
          {copied
            ? intl.formatMessage({ id: "connectors.handoff.link_copied", defaultMessage: "Link copied" })
            : intl.formatMessage({ id: "connectors.handoff.copy_secure_link", defaultMessage: "Copy secure link" })}
        </Button>
        <Button
          size="sm"
          variant="outline"
          className={PANEL_BUTTON_WRAP}
          onClick={() => void revealQr()}
          disabled={busy !== null}
          data-testid="handoff-show-qr"
        >
          {busy === "qr" ? (
            <Loader2 className="mr-1.5 size-4 animate-spin" />
          ) : (
            <QrCode className="mr-1.5 size-4" />
          )}
          {intl.formatMessage({
            id: "connectors.handoff.qr_button",
            defaultMessage: "Continue on another device",
          })}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        {intl.formatMessage(
          {
            id: "connectors.handoff.secure_link_hint",
            defaultMessage:
              "Paste the secure link into another browser on this phone to connect there — it signs you in once and expires in {minutes, plural, one {# minute} other {# minutes}}.",
          },
          { minutes },
        )}
      </p>
      {mintFailed && (
        <p className="text-xs text-block-text">
          {intl.formatMessage({
            id: "connectors.handoff.create_failed",
            defaultMessage: "We couldn’t create a secure link. Please try again.",
          })}
        </p>
      )}
      {copyBlocked && handoff && (
        <>
          <p className="text-xs text-block-text">
            {intl.formatMessage({
              id: "connectors.handoff.copy_blocked",
              defaultMessage: "Copy was blocked. Press and hold the link below to copy it.",
            })}
          </p>
          <Input
            readOnly
            value={handoff.url}
            aria-label={intl.formatMessage({
              id: "connectors.handoff.secure_link_label",
              defaultMessage: "Secure browser link",
            })}
            // Its `value` holds a one-time sign-in token.
            className={cn("h-9 text-base md:text-xs", NO_CAPTURE)}
            onFocus={(event) => event.currentTarget.select()}
          />
        </>
      )}
      {showQr && handoff && (
        <div className="flex flex-col items-start gap-2" data-testid="handoff-qr-panel">
          <HandoffQrCode
            url={handoff.url}
            label={intl.formatMessage({
              id: "connectors.handoff.qr_label",
              defaultMessage: "QR code of the secure link",
            })}
          />
          <p className="text-xs text-muted-foreground">
            {intl.formatMessage(
              {
                id: "connectors.handoff.qr_hint",
                defaultMessage:
                  "Scan it with your computer, tablet or another phone to connect there — it signs you in once and expires in {minutes, plural, one {# minute} other {# minutes}}.",
              },
              { minutes },
            )}
          </p>
        </div>
      )}
      {openByDefaultTip && (
        <div className="space-y-2" data-testid="handoff-open-by-default">
          <p className="text-xs text-muted-foreground">
            {intl.formatMessage(
              {
                id: "connectors.handoff.open_by_default_tip",
                defaultMessage:
                  "Keeps opening the {platform} app? On your phone: Settings → Apps → {platform} → Open by default → turn off “Open supported links”, then press Try again.",
              },
              values,
            )}
          </p>
          <Button
            size="sm"
            variant="outline"
            className={PANEL_BUTTON}
            onClick={() => {
              track("oauth_connect_recovery", { action: "try_again_app_opened" });
              onTryHere?.();
            }}
            data-testid="handoff-try-again"
          >
            {intl.formatMessage({ id: "connectors.stalled.retry", defaultMessage: "Try again" })}
          </Button>
        </div>
      )}
      <p
        className="flex items-center gap-2 text-xs text-muted-foreground"
        data-testid="handoff-waiting"
      >
        <Loader2 className="size-3.5 shrink-0 animate-spin" aria-hidden />
        {intl.formatMessage(
          {
            id: "connectors.handoff.waiting",
            defaultMessage:
              "Waiting for {platform}. This page continues on its own once the channel is connected.",
          },
          values,
        )}
      </p>
    </div>
  );
}
