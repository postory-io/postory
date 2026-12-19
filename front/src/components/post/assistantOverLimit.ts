import type { IntlShape } from "react-intl"
import { postLength } from "@/lib/postLength"
import {
  accountCharHardLimit, platformDisplayName, strictestTextLimit,
} from "@/components/post/sessionPostLimits"
import type { ConnectorResponse } from "@/types/connector"

type LimitConnector = Pick<ConnectorResponse, "platform"> & Partial<Pick<ConnectorResponse, "text_limits">>

/**
 * The line under an assistant reply for each part the server named still over
 * its cap (`parts_over_limit`, measured against `part_limit`). It never
 * contradicts the composer's counters, which show `count / accepted` per
 * account (`accountPublishCharLimit`):
 * - a part past what the account accepts names that limit ("X takes up to 280");
 * - a part only past the write-for advice (an X account whose tier is unread:
 *   280 advised, 25,000 accepted) or Cut's N is worded as a target
 *   ("Part 1 is 306 characters — aim for 280 for X");
 * - a part the client counts within the cap is left out.
 *
 * `connectors` are the accounts the edited copy goes to: the one account the
 * assistant points at, else every delivery target (empty when none is chosen).
 * `asked` is Cut's N: then the target is the user's own number, not a network's.
 */
export function assistantOverLimitNote(
  intl: Pick<IntlShape, "formatMessage">,
  { texts, over, partLimit, connectors, asked }: {
    texts: string[]
    over: number[]
    partLimit: number | null | undefined
    connectors: LimitConnector[]
    asked?: number
  },
): string {
  if (!over.length || !partLimit) return ""
  const single = texts.length === 1 ? "yes" : "no"
  const lines = over.flatMap((part) => {
    const text = texts[part - 1]
    if (text == null) return []
    const accepts = strictestTextLimit(connectors, [text])
    if (accepts) {
      const length = accepts.count
      if (length > accepts.limit) {
        return [intl.formatMessage(
          { id: "composer.assistant.part_over_accepted", defaultMessage: "{single, select, yes {The post is} other {Part {part} is}} {length, plural, one {# character} other {# characters}} — {network} takes up to {limit, number}." },
          { single, part, length, limit: accepts.limit, network: platformDisplayName(accepts.platform) },
        )]
      }
    }
    const advice = strictestTextLimit(connectors, [text], asked ? () => partLimit : accountCharHardLimit)
    const platform = advice?.platform ?? null
    const length = advice?.count ?? postLength(null, text)
    const limit = asked ? partLimit : advice?.limit ?? partLimit
    if (length <= limit) return []
    if (asked || !platform) {
      return [intl.formatMessage(
        { id: "composer.assistant.part_aim_for_plain", defaultMessage: "{single, select, yes {The post is} other {Part {part} is}} {length, plural, one {# character} other {# characters}} — aim for {limit, number}." },
        { single, part, length, limit },
      )]
    }
    return [intl.formatMessage(
      { id: "composer.assistant.part_aim_for", defaultMessage: "{single, select, yes {The post is} other {Part {part} is}} {length, plural, one {# character} other {# characters}} — aim for {limit, number} for {network}." },
      { single, part, length, limit, network: platformDisplayName(platform) },
    )]
  })
  return lines.join("\n\n")
}
