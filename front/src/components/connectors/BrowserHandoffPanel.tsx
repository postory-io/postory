"use client";

import { useRef, useState } from "react";
import { Check, Copy, Loader2, Smartphone } from "lucide-react";
import analytics from "@/lib/analytics";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { AppOpenedStall } from "@/components/connectors/AppOpenedStall";
import { NO_CAPTURE, PANEL_BUTTON } from "@/components/connectors/handoffStyles";
import {
  externalBrowserInstruction,
  type InAppBrowserInfo,
} from "@/lib/inAppBrowser";
import { cn } from "@/lib/utils";
import { createBrowserHandoff } from "@/services/auth";
import { ApiError } from "@/services/api";
import type {
  BrowserHandoffPlatform,
  BrowserHandoffSurface,
} from "@/types/auth";

interface BrowserHandoffPanelProps {
  platform: BrowserHandoffPlatform;
  platformLabel: string;
  surface: BrowserHandoffSurface;
  entryPoint?: string;
  browser: InAppBrowserInfo | null;
  onTryHere?: () => void;
  /**
   * Stall mode: on Android the provider's app claimed the authorize page and
   * this tab never left. Replaces the in-app-browser copy with `AppOpenedStall`:
   * Try again, the secure handoff (copy, QR) and — flag on, Chrome only —
   * Continue in Chrome for the SAME live `authUrl`, which is never shown.
   */
  appOpened?: { authUrl: string };
}

/**
 * The way out of a browser where the provider's sign-in cannot finish: an
 * in-app browser (a secure one-time link to Safari or Chrome), or — `appOpened`
 * — Android's provider app claiming the authorize page (`AppOpenedStall`).
 * No mode ever shows or copies a raw authorize URL.
 */
export function BrowserHandoffPanel({
  platform,
  platformLabel,
  surface,
  entryPoint,
  browser,
  onTryHere,
  appOpened,
}: BrowserHandoffPanelProps) {
  const intl = useIntl();
  const [handoffUrl, setHandoffUrl] = useState<string | null>(null);
  const [isCopying, setIsCopying] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const track = (event: string, extra?: Record<string, unknown>) => {
    analytics.capture(event, {
      platform,
      entry_point: entryPoint,
      detected_app: browser?.app,
      detected_os: browser?.os,
      ...extra,
    });
  };

  if (appOpened) {
    return (
      <AppOpenedStall
        platform={platform}
        platformLabel={platformLabel}
        surface={surface}
        onTryHere={onTryHere}
        authUrl={appOpened.authUrl}
        track={track}
      />
    );
  }

  const copySecureLink = async () => {
    setIsCopying(true);
    setError(null);
    setCopied(false);
    let linkReady = handoffUrl !== null;
    try {
      let url = handoffUrl;
      if (!url) {
        const response = await createBrowserHandoff(surface, platform);
        url = `${window.location.origin}/browser-handoff#token=${encodeURIComponent(response.token)}`;
        setHandoffUrl(url);
        linkReady = true;
        track("oauth_browser_handoff_created", { expires_in: response.expiresIn });
      }
      if (!navigator.clipboard?.writeText) throw new Error("clipboard_unavailable");
      await navigator.clipboard.writeText(url);
      setCopied(true);
      track("oauth_browser_handoff_copied");
    } catch (err) {
      // If creation succeeded but clipboard access failed, the read-only field
      // below is the manual fallback. API failures keep the action retryable.
      const clipboardFailure = linkReady;
      setError(
        clipboardFailure
          ? intl.formatMessage({ id: "connectors.handoff.copy_blocked_manual", defaultMessage: "Copy was blocked. Press and hold the link below to copy it manually." })
          : intl.formatMessage({ id: "connectors.handoff.create_link_failed", defaultMessage: "We couldn't create a secure link. Please try again." }),
      );
      track("oauth_browser_handoff_failed", {
        reason: clipboardFailure ? "clipboard" : "create_link",
      });
      if (!clipboardFailure && !(err instanceof ApiError)) {
        console.error("Could not create browser handoff:", err);
      }
    } finally {
      setIsCopying(false);
    }
  };

  return (
    <div
      className="space-y-3 rounded-lg border border-wait/40 bg-wait/5 p-3"
      data-testid="browser-handoff-panel"
    >
      <p className="flex items-center gap-2 text-sm font-medium">
        <Smartphone className="size-4 shrink-0 text-wait-text" />
        {intl.formatMessage({ id: "connectors.handoff.open_in_browser", defaultMessage: "Open Postory in Safari or Chrome" })}
      </p>
      <p className="text-xs text-muted-foreground">
        {browser
          ? browser.app !== "other app"
            ? intl.formatMessage({ id: "connectors.handoff.inside_app", defaultMessage: "You're viewing Postory inside {app}. {platform} authorization may not finish here." }, { app: browser.app, platform: platformLabel })
            : intl.formatMessage({ id: "connectors.handoff.inside_other_app", defaultMessage: "You're viewing Postory inside another app. {platform} authorization may not finish here." }, { platform: platformLabel })
          : intl.formatMessage({ id: "connectors.handoff.not_returned", defaultMessage: "{platform} authorization did not return to Postory." }, { platform: platformLabel })}
      </p>
      <p className="text-xs text-muted-foreground">
        {intl.formatMessage(externalBrowserInstruction(browser))}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          className={PANEL_BUTTON}
          onClick={() => void copySecureLink()}
          disabled={isCopying}
          data-testid="browser-handoff-copy"
        >
          {isCopying ? (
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
        {onTryHere && (
          <Button size="sm" variant="outline" className={PANEL_BUTTON} onClick={onTryHere}>
            {intl.formatMessage({ id: "connectors.handoff.try_here", defaultMessage: "Try in this browser" })}
          </Button>
        )}
      </div>
      {error && <p className="text-xs text-block-text">{error}</p>}
      {handoffUrl && (
        <Input
          ref={inputRef}
          readOnly
          value={handoffUrl}
          aria-label={intl.formatMessage({ id: "connectors.handoff.secure_link_label", defaultMessage: "Secure browser link" })}
          // Its `value` holds a one-time sign-in token.
          className={cn("h-9 text-base md:text-xs", NO_CAPTURE)}
          onFocus={(event) => event.currentTarget.select()}
          onClick={() => inputRef.current?.select()}
        />
      )}
    </div>
  );
}
