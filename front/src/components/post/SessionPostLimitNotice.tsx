"use client"

import { useState } from "react"
import { toast } from "sonner"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { fitSessionPost } from "@/services/sessions"
import { studioMutationError } from "@/lib/studioMutationError"
import { platformLabel } from "@/components/post/scheduleRowInsight"
import { resolveAccountParts, sharedPartsOf } from "@/lib/accountParts"
import { canThread } from "@/types/post"
import { accountPostLength } from "@/components/post/sessionPostLimits"
import type { SessionDetail, SessionPost } from "@/types/session"
import type { ConnectorResponse } from "@/types/connector"

interface SessionPostLimitNoticeProps {
  post: SessionPost
  sessionId?: string
  /** The account the card publishes to; none: only the platform's limit is known. */
  connector?: ConnectorResponse
  platform: string | null
  overLimitBy: number
  /** Thread parts over the account's limit, 1-based. */
  overParts: number[]
  accountLimit: number | null
  isGhost: boolean
  disabled: boolean
  /** Flush the card's unsaved edits; false when that failed. */
  beforeFit: () => Promise<boolean>
  onPostUpdate?: (session: SessionDetail) => void
  /** A post for several accounts: shows the account's tab, where its split version is. */
  onFitted?: (accountId: string) => void
}

/**
 * What the Studio card says when its text is over the limit of the account it
 * goes to — which parts, and a one-tap split to fit: a thread
 * written with no account keeps 500-character parts until a free X account (280)
 * is picked, and X refuses them at publish. In a post for several accounts the split
 * is that account's own version (`post_fit.split_request`).
 */
export function SessionPostLimitNotice({
  post, sessionId, connector, platform, overLimitBy, overParts, accountLimit, isGhost, disabled,
  beforeFit, onPostUpdate, onFitted,
}: SessionPostLimitNoticeProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const [isFitting, setIsFitting] = useState(false)
  if (overLimitBy <= 0 || !platform) return null

  const version = connector ? post.perConnectionSettings?.[connector.id] : undefined
  const canFit = Boolean(sessionId && connector && accountLimit && canThread(connector.platform) && !isGhost
    && version?.partsOverride == null && version?.contentOverride == null)

  const handleFit = async () => {
    if (!sessionId || !connector || !accountLimit || isFitting) return
    setIsFitting(true)
    try {
      if (!(await beforeFit())) return
      const session = await fitSessionPost(sessionId, post.id, connector.id)
      onPostUpdate?.(session)
      const fitted = session.posts.find((p) => p.id === post.id)
      // Success only once the saved post reads within the limit, part by part (a 200
      // over a stale part said "within 500" while the card still showed 639/500).
      const own = fitted?.perConnectionSettings?.[connector.id]
      const fittedParts = fitted
        ? resolveAccountParts(sharedPartsOf(fitted), { parts: own?.partsOverride, text: own?.contentOverride }, connector.platform)
        : []
      if (fittedParts.length === 0 || fittedParts.some((part) => accountPostLength(connector, part) > accountLimit)) {
        toast.error(formatMessage({ id: "post_studio.post.split_to_fit_failed", defaultMessage: "Couldn't split the post. Shorten it and try again." }))
        return
      }
      toast.success(formatMessage(
        { id: "post_studio.post.split_to_fit_done", defaultMessage: "Split into {count} parts, each within {limit} characters. Check the joins before you post." },
        { count: fittedParts.length, limit: accountLimit },
      ))
      onFitted?.(connector.id)
    } catch (error) {
      toast.error(studioMutationError(error, formatMessage({ id: "post_studio.post.split_to_fit_failed", defaultMessage: "Couldn't split the post. Shorten it and try again." }), formatMessage))
    } finally {
      setIsFitting(false)
    }
  }

  return (
    <div role="status" data-testid="session-post-limit-notice" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-block-text">
      <p>
        {overParts.length > 0 && accountLimit
          ? formatMessage(
            { id: "post_studio.post.parts_over_account_limit", defaultMessage: "{count, plural, one {Part {parts} is} other {Parts {parts} are}} over the {limit}-character limit of this {platform} channel, so the thread can't be published yet." },
            { count: overParts.length, parts: intl.formatList(overParts.map(String), { type: "conjunction" }), limit: accountLimit, platform: platformLabel(platform) },
          )
          : formatMessage({ id: "post_studio.post.over_limit", defaultMessage: "Over the {platform} limit. Trim {count, plural, one {# character} other {# characters}} before publishing." }, {
            platform: platformLabel(platform),
            count: overLimitBy,
          })}
      </p>
      {canFit && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="h-7 px-2 text-xs"
          disabled={disabled || isFitting}
          onClick={(e) => { e.stopPropagation(); void handleFit() }}
        >
          {formatMessage({ id: "post_studio.post.split_to_fit", defaultMessage: "Split to fit {limit}" }, { limit: accountLimit })}
        </Button>
      )}
    </div>
  )
}
