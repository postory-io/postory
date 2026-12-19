import type { IntlShape } from "react-intl"
import type { AutoPlug } from "@/types/post"
import { cloudLines } from "@/lib/cloudLines"

/** The windows the API takes (`plugs/config.WINDOW_MINUTES`). */
export const AUTO_PLUG_WINDOWS = [60, 360, 720, 1440, 4320, 10080] as const
export const AUTO_PLUG_MAX_LIKES = 100000
export const AUTO_PLUG_DEFAULT: AutoPlug = { minLikes: 10, windowMinutes: 1440, reply: "", repost: false }

/** What a save sends: the plug when it has an action (its threshold in range), else none. */
export function autoPlugToSave(plug: AutoPlug | null): AutoPlug | null {
  if (!plug || (!plug.reply.trim() && !plug.repost)) return null
  return {
    ...plug,
    minLikes: Math.min(AUTO_PLUG_MAX_LIKES, Math.max(1, Math.round(plug.minLikes) || 1)),
    reply: plug.reply.trim(),
  }
}

/** Why a run failed (`services/plugs/codes.py`), in the user's language. */
export function autoPlugReason(code: string | null, formatMessage: IntlShape["formatMessage"]): string {
  switch (code) {
    case "auth":
      return formatMessage({ id: "auto_plug.reason.auth", defaultMessage: "the channel needs reconnecting" })
    case "rate_limited":
      return formatMessage({ id: "auto_plug.reason.rate_limited", defaultMessage: "the network's rate limit was reached" })
    case "refused":
      return formatMessage({ id: "auto_plug.reason.refused", defaultMessage: "the network refused it" })
    case "unconfirmed":
      return formatMessage({ id: "auto_plug.reason.unconfirmed", defaultMessage: "couldn't confirm it went out — check the post" })
    case "no_plan":
      return cloudLines.autoPlugNoPlan?.(formatMessage)
        ?? formatMessage({ id: "auto_plug.reason.platform_error", defaultMessage: "the network didn't answer" })
    default:
      return formatMessage({ id: "auto_plug.reason.platform_error", defaultMessage: "the network didn't answer" })
  }
}
