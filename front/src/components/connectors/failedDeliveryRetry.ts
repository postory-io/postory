"use client";

import type { IntlShape } from "react-intl";
import { toast } from "sonner";

import { apiErrorText } from "@/lib/apiErrorText";
import { atHandle } from "@/lib/platformNames";
import { listScheduledPosts, reArmFailedDeliveries } from "@/services/scheduled-posts";
import type { ConnectorResponse } from "@/types/connector";

/**
 * After a (re)connect: if this account has deliveries that failed while it was
 * broken, say so and offer to re-queue them. Nothing used to lead back to
 * them — the token was fixed and the posts stayed failed forever. Every
 * reconnect offers it: Settings → Channels and the one in place (ReconnectHost).
 */
export async function offerFailedDeliveryRetry(connection: ConnectorResponse, intl: IntlShape): Promise<void> {
  try {
    const { scheduledPosts, total } = await listScheduledPosts({
      connectionId: connection.id,
      status: "failed",
      // A failed reply is a failed delivery too.
      includeReplies: true,
    });
    // `total` is the server's own count, so a user with more failures than one
    // page still reads the real number.
    const count = total || scheduledPosts.length;
    if (count === 0) return;
    const handle = connection.platform_username
      ? atHandle(connection.platform_username, connection.platform)
      : intl.formatMessage({
          id: "accounts.toast.this_account",
          defaultMessage: "this channel",
        });
    toast.error(
      intl.formatMessage(
        {
          id: "accounts.toast.deliveries_failed",
          defaultMessage:
            "{count, plural, one {# delivery} other {# deliveries}} failed on {handle}",
        },
        { count, handle },
      ),
      {
        duration: 30000,
        closeButton: true,
        action: {
          label: intl.formatMessage({
            id: "accounts.toast.retry_them",
            defaultMessage: "Retry them",
          }),
          onClick: () => {
            void (async () => {
              try {
                const { scheduledPosts: rearmed } =
                  await reArmFailedDeliveries(connection.id);
                toast.success(
                  intl.formatMessage(
                    {
                      id: "accounts.toast.rescheduled",
                      defaultMessage:
                        "{count, plural, one {# delivery} other {# deliveries}} re-scheduled",
                    },
                    { count: rearmed.length },
                  ),
                );
              } catch (err) {
                // The server says WHY (a token that died again, a connection
                // that is gone) — a bare generic line hid the only useful part.
                toast.error(intl.formatMessage({
                  id: "accounts.toast.reschedule_failed",
                  defaultMessage: "Couldn't re-schedule those deliveries",
                }), {
                  description: apiErrorText(err, intl),
                });
              }
            })();
          },
        },
      },
    );
  } catch {
    // A failed read here must not spoil a successful connect.
  }
}
