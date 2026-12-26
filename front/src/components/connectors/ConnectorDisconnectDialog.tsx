"use client";

import { useEffect, useState, type ReactNode } from "react";
import { FormattedMessage, useIntl } from "react-intl";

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
import { useNetworks } from "@/contexts/NetworksContext";
import { hasAccountData } from "@/lib/accountDataPlatforms";
import { platformName } from "@/lib/platformNames";
import { listScheduledPosts } from "@/services/scheduled-posts";

/** Networks whose access Postory cannot end itself on a disconnect (back `services/connector_revoke.py`): no revoke
 * endpoint for their tokens, so the user removes Postory there too. */
const NO_PROVIDER_REVOKE = new Set(["threads", "linkedin", "instagram", "facebook", "pinterest", "snapchat"]);

interface ConnectorDisconnectDialogProps {
  displayName: string;
  platform: string;
  /** Reconnect exists for this channel (not paused, not held by Postory Cloud): offered instead. */
  canReconnect?: boolean;
  onDisconnect: () => void;
  /** When given, the dialog counts this account's queued deliveries first. */
  connectionId?: string;
  trigger?: ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** A disconnect is in flight: the confirm takes no second click. */
  pending?: boolean;
}

export function ConnectorDisconnectDialog({
  displayName,
  platform,
  canReconnect = false,
  onDisconnect,
  connectionId,
  trigger,
  open,
  onOpenChange,
  pending = false,
}: ConnectorDisconnectDialogProps) {
  // Controlled by the parent where it has state (the overflow menu), otherwise
  // by the trigger — either way the component knows when it is open, which is
  // what the delivery count below needs.
  const intl = useIntl();
  useNetworks();
  const [selfOpen, setSelfOpen] = useState(false);
  const isOpen = open ?? selfOpen;
  const setOpen = (next: boolean) => {
    setSelfOpen(next);
    onOpenChange?.(next);
  };

  // Disconnecting cascades the account's scheduled_posts rows away, so a queued
  // delivery vanishes with it. The old copy ("all data will be removed") never
  // said that, and nothing else warned the user.
  const [queued, setQueued] = useState<number | null>(null);
  useEffect(() => {
    if (!isOpen || !connectionId) return;
    let cancelled = false;
    void (async () => {
      try {
        const [pending, reminded] = await Promise.all([
          listScheduledPosts({ connectionId, status: "pending", includeReplies: true }),
          listScheduledPosts({ connectionId, status: "reminded", includeReplies: true }),
        ]);
        if (!cancelled) setQueued(pending.total + reminded.total);
      } catch {
        // Silence: an unavailable count must not block a disconnect.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [isOpen, connectionId]);

  return (
    <AlertDialog open={isOpen} onOpenChange={setOpen}>
      {trigger && <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger>}
      <AlertDialogContent data-testid="disconnect-dialog">
        <AlertDialogHeader>
          <AlertDialogTitle>
            {intl.formatMessage(
              {
                id: "connectors.disconnect.title",
                defaultMessage: "Disconnect {name}?",
              },
              { name: displayName },
            )}
          </AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="space-y-2">
              {queued ? (
                <p className="font-medium text-foreground">
                  <FormattedMessage
                    id="connectors.disconnect.queued"
                    defaultMessage="{count, plural, one {# scheduled delivery will be cancelled.} other {# scheduled deliveries will be cancelled.}}"
                    values={{ count: queued }}
                  />
                </p>
              ) : null}
              <p>
                {hasAccountData(platform) ? (
                  <FormattedMessage
                    id="connectors.disconnect.deletes_data"
                    defaultMessage="This deletes the channel's saved posts, comments and analytics history, its list of sent posts, posting slots and settings, and the text you wrote only for it in drafts. It can't be undone."
                  />
                ) : platform === "youtube" ? (
                  // Its drafts keep the title, description and tags for the next connect (`youtube_data.keep_authored`).
                  <FormattedMessage
                    id="connectors.disconnect.deletes_youtube"
                    defaultMessage="This deletes the channel's list of sent posts, posting slots and settings. It can't be undone."
                  />
                ) : (
                  <FormattedMessage
                    id="connectors.disconnect.deletes"
                    defaultMessage="This deletes the channel's list of sent posts, posting slots and settings, and the text you wrote only for it in drafts. It can't be undone."
                  />
                )}
              </p>
              <p>
                <FormattedMessage
                  id="connectors.disconnect.stays"
                  defaultMessage="Your drafts and everything already published on {platform} stay."
                  values={{ platform: platformName(platform) }}
                />
              </p>
              {NO_PROVIDER_REVOKE.has(platform) && (
                <p>
                  <FormattedMessage
                    id="connectors.disconnect.revoke_there"
                    defaultMessage="{platform} doesn't let apps end their own access. To end it there too, remove Postory in your {platform} settings."
                    values={{ platform: platformName(platform) }}
                  />
                </p>
              )}
              {canReconnect && (
                <p>
                  <FormattedMessage
                    id="connectors.disconnect.reconnect_instead"
                    defaultMessage="Only need to renew access? Reconnect keeps everything."
                  />
                </p>
              )}
            </div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>
            <FormattedMessage id="common.cancel" defaultMessage="Cancel" />
          </AlertDialogCancel>
          <AlertDialogAction
            onClick={onDisconnect}
            disabled={pending}
            variant="danger"
          >
            <FormattedMessage
              id="connectors.disconnect.confirm"
              defaultMessage="Disconnect"
            />
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
