import type { IntlShape } from "react-intl"
import { toast } from "sonner"

import { platformLabel } from "@/components/post/scheduleRowInsight"
import { requiresReconnectForAutoPublish } from "@/components/post/scheduleAccountAvailability"
import { ApiError, notifyXReauth } from "@/services/api"
import { openChannelSettings } from "@/components/post/composerChannels"
import { accountTarget, reconnectChannel } from "@/components/connectors/reconnect"
import { accountLabel, atHandle } from "@/lib/platformNames"
import type { ConnectorResponse } from "@/types/connector"

/**
 * The 409 a schedule save gets when an account it arms for Auto-publish can no
 * longer publish (`back/app/services/delivery_rearm.reconnect_required`, code
 * `reconnect_required`, fields `handle` and `platform`) — the server checks the
 * token when Schedule is pressed. Names the account and offers Reconnect.
 * Nothing was saved. Returns whether it handled `err`.
 */
export function toastReconnectRequired(err: unknown, formatMessage: IntlShape["formatMessage"], title?: string): boolean {
  if (!(err instanceof ApiError) || err.code !== "reconnect_required") return false
  const handle = typeof err.body?.handle === "string" ? err.body.handle : ""
  const platform = typeof err.body?.platform === "string" ? err.body.platform : null
  const reason = formatMessage(
    {
      id: "composer.toast.reconnect_account_before_publish",
      defaultMessage: "Your {platform} channel {handle} needs reconnecting before we can publish to it.",
    },
    { platform: platformLabel(platform), handle: handle ? atHandle(handle, platform) : "" },
  )
  // `title`: what the refusal meant for the action that needed it, the account under it.
  toast.error(
    title ?? reason,
    {
      ...(title ? { description: reason } : {}),
      action: {
        label: formatMessage({ id: "posts.card.reconnect_now", defaultMessage: "Reconnect now" }),
        // The network's flow, over the composer: its sign-in updates the account's row.
        onClick: () => reconnectChannel({ platform }, "composer"),
      },
      duration: 10_000,
    },
  )
  return true
}

/**
 * The one check a Queue runs before it sends (the composer's Add to queue, the
 * posts list card's Queue): an account paused over the plan's channel slots
 * (`suspended`, which the server refuses with a 409) or one whose token needs a
 * reconnect is said here with its way out, and nothing is sent. A legacy X
 * account opens the reconnect-to-X modal. Returns whether it refused.
 */
export function refuseUnqueueable(
  accounts: readonly (Pick<ConnectorResponse, "id" | "suspended" | "requires_reauth" | "token_status" | "platform" | "platform_username" | "platform_display_name"> & Partial<Pick<ConnectorResponse, "auth_variant">>)[],
  formatMessage: IntlShape["formatMessage"],
): boolean {
  const suspended = accounts.filter((account) => account.suspended)
  if (suspended.length > 0) {
    toast.error(
      formatMessage({
        id: "connectors.problem.suspended_monthly",
        defaultMessage:
          "This channel is paused: it is past the ones you have included. Get more channels to bring it back, or disconnect another one.",
      }),
      {
        description: suspended.map((account) => `${platformLabel(account.platform)} ${accountLabel(account)}`).join(", "),
        action: {
          label: formatMessage({ id: "composer.channels.manage", defaultMessage: "Manage channels" }),
          onClick: () => openChannelSettings(),
        },
        duration: 10_000,
      },
    )
    return true
  }
  if (accounts.some((account) => account.requires_reauth)) {
    notifyXReauth()
    return true
  }
  const dead = accounts.filter((account) => requiresReconnectForAutoPublish(account))
  if (dead.length > 0) {
    toast.error(
      formatMessage({ id: "composer.toast.reconnect_before_scheduling", defaultMessage: "Reconnect every selected channel before scheduling." }),
      {
        action: {
          label: formatMessage({ id: "posts.card.reconnect_now", defaultMessage: "Reconnect now" }),
          // One account: its own flow, here; several: Channels.
          onClick: () => reconnectChannel(dead.length === 1 ? accountTarget(dead[0]) : null, "composer"),
        },
      },
    )
    return true
  }
  return false
}
