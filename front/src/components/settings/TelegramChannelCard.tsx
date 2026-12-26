"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Image from "next/image";
import { Check, Copy, ExternalLink, Loader2 } from "lucide-react";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { FormattedMessage, useIntl, type IntlShape } from "react-intl";
import { toast } from "sonner";

import { useAccessState } from "@/hooks/useAccessState";
import { ApiError } from "@/services/api";
import {
  createTelegramLink,
  disconnectTelegram,
  getTelegramStatus,
  sendTelegramTestMessage,
} from "@/services/telegram";
import type {
  TelegramLinkResponse,
  TelegramStatusResponse,
} from "@/types/telegram";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { TELEGRAM_BOT } from "@/edition/site";
import { Switch } from "@/components/ui/switch";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";

const POLL_INTERVAL_MS = 2000;

// In the app's locale (intl), not the browser's: a uk user on an en browser
// read "…".
function formatConnectedAt(
  iso: string | null | undefined,
  formatDate: IntlShape["formatDate"],
): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return formatDate(d, { year: "numeric", month: "short", day: "numeric" });
}

/**
 * A Telegram API failure in the app locale. The server's `detail` is English
 * prose, never shown as is: a known status gets its own message, the rest the
 * caller's fallback.
 */
function telegramErrorMessage(intl: IntlShape, error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  switch (error.status) {
    case 503:
      return intl.formatMessage({
        id: "settings.telegram.error_unavailable",
        defaultMessage: "Telegram is unavailable right now. Try again in a moment.",
      });
    case 409:
      return intl.formatMessage({
        id: "settings.telegram.error_not_connected",
        defaultMessage: "No active Telegram connection. Connect first.",
      });
    case 410:
      return intl.formatMessage({
        id: "settings.telegram.error_bot_blocked",
        defaultMessage: "Telegram says the bot is blocked. Reconnect to fix.",
      });
    case 429:
      return intl.formatMessage({
        id: "settings.telegram.error_rate_limited",
        defaultMessage: "Telegram is limiting messages. Try again in a minute.",
      });
    default:
      return fallback;
  }
}

interface TelegramChannelCardProps {
  telegramEnabled?: boolean;
  onToggleTelegram?: (checked: boolean) => void;
  toggleSaving?: boolean;
}

const STATUS_FAILED_TOAST_ID = "telegram-status-failed";

export function TelegramChannelCard({
  telegramEnabled,
  onToggleTelegram,
  toggleSaving,
}: TelegramChannelCardProps = {}) {
  const intl = useIntl();
  const { planFirst } = useAccessState();
  const [status, setStatus] = useState<TelegramStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [link, setLink] = useState<TelegramLinkResponse | null>(null);
  const [creatingLink, setCreatingLink] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [testing, setTesting] = useState(false);
  const [copied, setCopied] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const fetchStatus = useCallback(async () => {
    try {
      const data = await getTelegramStatus();
      setStatus(data);
      return data;
    } catch (error) {
      if (error instanceof ApiError) {
        toast.error(
          telegramErrorMessage(
            intl,
            error,
            intl.formatMessage({
              id: "settings.telegram.status_failed",
              defaultMessage: "Couldn't load your Telegram connection.",
            }),
          ),
          // One toast per failure, however often the load runs: the mount effect runs
          // again when the app's locale resolves (and twice under StrictMode).
          { id: STATUS_FAILED_TOAST_ID },
        );
      }
      return null;
    }
  }, [intl]);

  useEffect(() => {
    fetchStatus().finally(() => setLoading(false));
  }, [fetchStatus]);

  const stopPolling = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  useEffect(() => () => stopPolling(), [stopPolling]);

  const handleConnect = async () => {
    if (planFirst()) return;
    setCreatingLink(true);
    try {
      const data = await createTelegramLink();
      setLink(data);
      setDialogOpen(true);

      // Start polling for the bind to happen.
      stopPolling();
      pollRef.current = setInterval(async () => {
        const next = await fetchStatus();
        if (next?.connected) {
          stopPolling();
          setDialogOpen(false);
          setLink(null);
          toast.success(intl.formatMessage({ id: "settings.telegram.connected_toast", defaultMessage: "Telegram connected." }));
        }
      }, POLL_INTERVAL_MS);
    } catch (error) {
      toast.error(
        telegramErrorMessage(
          intl,
          error,
          intl.formatMessage({ id: "settings.telegram.connect_failed", defaultMessage: "Failed to start Telegram connection." }),
        ),
      );
    } finally {
      setCreatingLink(false);
    }
  };

  const handleDialogChange = (open: boolean) => {
    setDialogOpen(open);
    if (!open) {
      stopPolling();
      setLink(null);
      setCopied(false);
    }
  };

  const handleTest = async () => {
    setTesting(true);
    try {
      await sendTelegramTestMessage();
      toast.success(intl.formatMessage({ id: "settings.telegram.test_sent", defaultMessage: "Test message sent. Check Telegram." }));
    } catch (error) {
      toast.error(
        telegramErrorMessage(
          intl,
          error,
          intl.formatMessage({ id: "settings.telegram.test_failed", defaultMessage: "Failed to send test message." }),
        ),
      );
      if (error instanceof ApiError && error.status === 410) {
        // Bot was blocked — refresh status so UI updates.
        await fetchStatus();
      }
    } finally {
      setTesting(false);
    }
  };

  const handleDisconnect = async () => {
    setDisconnecting(true);
    try {
      await disconnectTelegram();
      await fetchStatus();
      toast.success(intl.formatMessage({ id: "settings.telegram.disconnected_toast", defaultMessage: "Telegram disconnected." }));
    } catch (error) {
      toast.error(
        telegramErrorMessage(
          intl,
          error,
          intl.formatMessage({ id: "settings.telegram.disconnect_failed", defaultMessage: "Failed to disconnect Telegram." }),
        ),
      );
    } finally {
      setDisconnecting(false);
    }
  };

  const handleCopy = async () => {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link.deep_link);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error(intl.formatMessage({ id: "settings.telegram.copy_failed", defaultMessage: "Failed to copy link." }));
    }
  };

  if (loading) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Telegram</CardTitle>
          <CardDescription>
            <FormattedMessage id="settings.telegram.description_short" defaultMessage="Get your Postory notifications instantly in Telegram." />
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex items-center text-muted-foreground text-sm">
            <Loader2 className="size-4 animate-spin mr-2" />
            <FormattedMessage id="settings.telegram.loading" defaultMessage="Loading…" />
          </div>
        </CardContent>
      </Card>
    );
  }

  const isConnected = !!status?.connected;
  // A server with no bot of its own has nothing to connect here.
  if (!isConnected && status && (status.available === false || !(status.bot_username || TELEGRAM_BOT))) return null;

  return (
    <>
      <Card>
        <CardHeader>
          <div className="flex items-start justify-between gap-4">
            <div>
              <CardTitle className="flex items-center gap-2">
                <PlatformBadge platform="telegram" size={18} />
                Telegram
              </CardTitle>
              <CardDescription className="mt-2">
                <FormattedMessage
                  id="settings.telegram.description"
                  defaultMessage="Get your Postory notifications instantly in Telegram. Works on iPhone, Android, and desktop."
                />
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {isConnected ? (
            <div
              className="rounded-md border bg-muted/30 px-3 py-2 text-sm"
              data-testid="telegram-status"
            >
              <div className="font-medium">
                {status?.tg_username ? (
                  <FormattedMessage
                    id="settings.telegram.connected_as"
                    defaultMessage="Connected as {name}"
                    values={{ name: `@${status.tg_username}` }}
                  />
                ) : status?.tg_first_name ? (
                  <FormattedMessage
                    id="settings.telegram.connected_as"
                    defaultMessage="Connected as {name}"
                    values={{ name: status.tg_first_name }}
                  />
                ) : (
                  <FormattedMessage id="settings.telegram.connected" defaultMessage="Connected" />
                )}
              </div>
              {status?.connected_at && (
                <div className="text-xs text-muted-foreground mt-0.5">
                  <FormattedMessage
                    id="settings.telegram.since"
                    defaultMessage="Since {date}"
                    values={{ date: formatConnectedAt(status.connected_at, intl.formatDate) }}
                  />
                </div>
              )}
            </div>
          ) : (
            <div className="text-sm text-muted-foreground" data-testid="telegram-status">
              <FormattedMessage
                id="settings.telegram.not_connected"
                defaultMessage="Not connected yet. Click {connect} to open our bot and tap {start} — it takes 5 seconds."
                values={{
                  connect: (
                    <strong>
                      <FormattedMessage id="settings.telegram.connect" defaultMessage="Connect Telegram" />
                    </strong>
                  ),
                  start: (
                    <strong>
                      <FormattedMessage id="settings.telegram.start_button" defaultMessage="Start" />
                    </strong>
                  ),
                }}
              />
            </div>
          )}

          {onToggleTelegram && (
            <div className="flex items-center justify-between border-t pt-4">
              <div>
                <div className="text-sm font-medium">
                  <FormattedMessage id="settings.telegram.toggle_title" defaultMessage="Notifications to Telegram" />
                </div>
                <div className="text-xs text-muted-foreground">
                  <FormattedMessage
                    id="settings.telegram.toggle_description"
                    defaultMessage="Every in-app notification will also be delivered to your Telegram chat with @{bot}."
                    values={{ bot: status?.bot_username || TELEGRAM_BOT }}
                  />
                </div>
              </div>
              <Switch
                checked={!!telegramEnabled}
                onCheckedChange={onToggleTelegram}
                disabled={!!toggleSaving}
                aria-label={intl.formatMessage({ id: "settings.telegram.toggle_title", defaultMessage: "Notifications to Telegram" })}
              />
            </div>
          )}
        </CardContent>
        <CardFooter>
          {isConnected ? (
            <div className="flex items-center gap-2">
              <Button
                onClick={handleTest}
                disabled={testing || disconnecting}
              >
                {testing && (
                  <Loader2 className="size-4 animate-spin mr-2" />
                )}
                <FormattedMessage id="settings.telegram.test_message" defaultMessage="Test message" />
              </Button>
              <AlertDialog>
                <AlertDialogTrigger asChild>
                  <Button variant="outline" disabled={disconnecting || testing}>
                    {disconnecting && (
                      <Loader2 className="size-4 animate-spin mr-2" />
                    )}
                    <FormattedMessage id="settings.telegram.disconnect" defaultMessage="Disconnect" />
                  </Button>
                </AlertDialogTrigger>
                <AlertDialogContent>
                  <AlertDialogHeader>
                    <AlertDialogTitle>
                      <FormattedMessage id="settings.telegram.disconnect_title" defaultMessage="Disconnect Telegram?" />
                    </AlertDialogTitle>
                    <AlertDialogDescription>
                      <FormattedMessage
                        id="settings.telegram.disconnect_description"
                        defaultMessage="You'll stop receiving Postory notifications in Telegram. You can reconnect any time."
                      />
                    </AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel>
                      <FormattedMessage id="settings.telegram.cancel" defaultMessage="Cancel" />
                    </AlertDialogCancel>
                    <AlertDialogAction onClick={handleDisconnect}>
                      <FormattedMessage id="settings.telegram.disconnect" defaultMessage="Disconnect" />
                    </AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            </div>
          ) : (
            <Button onClick={handleConnect} disabled={creatingLink}>
              {creatingLink && (
                <Loader2 className="size-4 animate-spin mr-2" />
              )}
              <FormattedMessage id="settings.telegram.connect" defaultMessage="Connect Telegram" />
            </Button>
          )}
        </CardFooter>
      </Card>

      <Dialog open={dialogOpen} onOpenChange={handleDialogChange}>
        <DialogContent className="sm:max-w-md" data-testid="telegram-connect-dialog">
          <DialogHeader>
            <DialogTitle>
              <FormattedMessage id="settings.telegram.connect" defaultMessage="Connect Telegram" />
            </DialogTitle>
            <DialogDescription>
              <FormattedMessage
                id="settings.telegram.dialog_description"
                defaultMessage="Open the bot and tap {start}. This dialog will close automatically once you're connected."
                values={{
                  start: (
                    <strong>
                      <FormattedMessage id="settings.telegram.start_button" defaultMessage="Start" />
                    </strong>
                  ),
                }}
              />
            </DialogDescription>
          </DialogHeader>

          {link && (
            <div className="flex flex-col gap-4">
              <a
                href={link.deep_link}
                target="_blank"
                rel="noopener noreferrer"
                className="w-full"
                data-testid="telegram-deep-link"
              >
                <Button className="w-full max-sm:h-auto max-sm:min-h-10 max-sm:whitespace-normal max-sm:py-2">
                  <ExternalLink className="size-4 mr-2" />
                  <FormattedMessage
                    id="settings.telegram.open_bot"
                    defaultMessage="Open @{bot} in Telegram"
                    values={{ bot: link.bot_username }}
                  />
                </Button>
              </a>

              <div className="flex items-center gap-2">
                <div className="flex-1 border-t" />
                <span className="text-xs text-muted-foreground">
                  <FormattedMessage
                    id="settings.telegram.scan_hint"
                    defaultMessage="or scan with your phone camera (not telegram QR scanner)"
                  />
                </span>
                <div className="flex-1 border-t" />
              </div>

              <div className="flex justify-center">
                <div className="rounded-md border bg-white p-3">
                  <Image
                    src={link.qr_data_url}
                    alt={intl.formatMessage({ id: "settings.telegram.qr_alt", defaultMessage: "Telegram bot QR code" })}
                    width={200}
                    height={200}
                    unoptimized
                    className="ph-no-capture"
                  />
                </div>
              </div>

              <button
                onClick={handleCopy}
                data-testid="telegram-copy-link"
                className="text-xs text-muted-foreground hover:text-foreground flex items-center justify-center gap-1.5 pointer-coarse:-my-2 pointer-coarse:py-3.5"
              >
                {copied ? (
                  <>
                    <Check className="size-3" />
                    <FormattedMessage id="settings.telegram.copied" defaultMessage="Copied" />
                  </>
                ) : (
                  <>
                    <Copy className="size-3" />
                    <FormattedMessage id="settings.telegram.copy_link" defaultMessage="Copy link" />
                  </>
                )}
              </button>

              <div className="flex items-center justify-center text-xs text-muted-foreground gap-2">
                <Loader2 className="size-3 animate-spin" />
                <FormattedMessage
                  id="settings.telegram.waiting"
                  defaultMessage="Waiting for you to tap {start}…"
                  values={{
                    start: <FormattedMessage id="settings.telegram.start_button" defaultMessage="Start" />,
                  }}
                />
              </div>
            </div>
          )}

          <DialogFooter>
            <Button
              variant="ghost"
              onClick={() => handleDialogChange(false)}
            >
              <FormattedMessage id="settings.telegram.cancel" defaultMessage="Cancel" />
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
