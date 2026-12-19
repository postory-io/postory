"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { cn } from "@/lib/utils";
import { safeLocalStorage } from "@/lib/safeStorage";
import { ApiError } from "@/services/api";
import { getTelegramStatus } from "@/services/telegram";

const DEFAULT_DISMISS_LS_KEY = "postory-planner-telegram-banner-dismissed";
const SETTINGS_HREF = "/settings/general?tab=notifications";

type ConnectTelegramBannerProps = {
  storageKey?: string;
  className?: string;
  /** Shown only while true; the status read runs from mount either way, so a
   *  host can start it early and know the answer when it wants the banner. */
  active?: boolean;
  /** Called once, when the first read has decided whether the banner shows. */
  onSettled?: () => void;
};

export function ConnectTelegramBanner({
  storageKey = DEFAULT_DISMISS_LS_KEY,
  className,
  active = true,
  onSettled,
}: ConnectTelegramBannerProps = {}) {
  const intl = useIntl();
  const [show, setShow] = useState(false);
  const onSettledRef = useRef(onSettled);
  useEffect(() => {
    onSettledRef.current = onSettled;
  }, [onSettled]);

  useEffect(() => {
    let cancelled = false;
    if (typeof window !== "undefined" && safeLocalStorage.getItem(storageKey) === "1") {
      onSettledRef.current?.();
      return;
    }
    (async () => {
      try {
        const status = await getTelegramStatus();
        if (!cancelled && !status.connected && status.available !== false) setShow(true);
      } catch (error) {
        if (!(error instanceof ApiError)) return;
      } finally {
        if (!cancelled) onSettledRef.current?.();
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [storageKey]);

  if (!show || !active) return null;

  const handleDismiss = () => {
    safeLocalStorage.setItem(storageKey, "1");
    setShow(false);
  };

  const connectAriaLabel = intl.formatMessage({
    id: "calendar.page.telegram_connect_aria",
    defaultMessage: "Connect Telegram for notifications",
  });
  const dismissAriaLabel = intl.formatMessage({
    id: "calendar.page.telegram_dismiss_aria",
    defaultMessage: "Dismiss",
  });

  return (
    <div
      className={cn(
        "w-full lg:w-1/2 rounded-xl border border-line2 bg-panel px-4 py-3 flex items-start gap-3",
        className
      )}
    >
      <Link
        href={SETTINGS_HREF}
        aria-label={connectAriaLabel}
        className="flex items-start gap-3 flex-1 min-w-0"
      >
        <PlatformBadge platform="telegram" size={36} />
        <span className="flex-1 min-w-0">
          <span className="block text-sm font-semibold text-foreground">
            <FormattedMessage
              id="calendar.page.telegram_banner_title"
              defaultMessage="Connect Telegram"
            />
          </span>
          <span className="block text-xs text-foreground-secondary mt-0.5 leading-relaxed">
            <FormattedMessage
              id="calendar.page.telegram_banner_desc"
              defaultMessage="Get post reminders and notifications instantly in Telegram — works on iPhone, Android, and desktop. Click to connect in 5 seconds."
            />
          </span>
        </span>
      </Link>
      <button
        type="button"
        onClick={handleDismiss}
        aria-label={dismissAriaLabel}
        className={cn(
          "relative size-6 grid place-items-center shrink-0 transition-colors before:absolute before:-inset-1.5 before:content-[''] md:before:content-none",
          "text-muted-foreground hover:text-foreground hover:bg-muted"
        )}
      >
        <X className="size-3.5" />
      </button>
    </div>
  );
}
