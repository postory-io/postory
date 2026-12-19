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
import { listScheduledPosts } from "@/services/scheduled-posts";

interface ConnectorDisconnectDialogProps {
  displayName: string;
  platformName: string;
  isX?: boolean;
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
  platformName,
  isX = false,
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
          <AlertDialogDescription>
            {queued ? (
              <>
                <span className="font-medium text-foreground">
                  <FormattedMessage
                    id="connectors.disconnect.queued"
                    defaultMessage="{count, plural, one {# scheduled delivery will be cancelled.} other {# scheduled deliveries will be cancelled.}}"
                    values={{ count: queued }}
                  />
                </span>{" "}
              </>
            ) : null}
            {isX ? (
              <FormattedMessage
                id="connectors.disconnect.x_data_retention"
                defaultMessage="Saved X posts and replies will be removed. To see them again, reconnect the channel and refresh its data."
              />
            ) : (
              <FormattedMessage
                id="connectors.disconnect.reconnect_required"
                defaultMessage="To use this {platform} channel again, you will need to reconnect and authorize access. Disconnecting does not delete posts already published on the platform."
                values={{ platform: platformName }}
              />
            )}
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
