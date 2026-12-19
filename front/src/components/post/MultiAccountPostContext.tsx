"use client"

import { Pencil, Users } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { CardAvatars } from "@/components/calendar/cards/CardAvatars"
import type { StudioAccountRef } from "@/components/studio/workspace/types"

/**
 * A multi-channel post's avatar: its accounts stacked down the avatar column,
 * each with its network badge, up to three then "+N" — the posts list's own
 * column (listCardVocabulary). Accounts not loaded yet: the neutral people mark.
 */
export function MultiAccountAvatar({ accounts = [] }: { accounts?: StudioAccountRef[] }) {
  if (accounts.length < 2) {
    return (
      <div className="flex size-9 items-center justify-center rounded-full bg-muted text-muted-foreground">
        <Users className="size-4" />
      </div>
    )
  }
  const rows = accounts.map((account) => ({
    id: account.id,
    socialConnectionId: account.id,
    socialConnectionUsername: account.platform_username,
    socialConnectionPlatform: account.platform,
    socialConnectionAvatarUrl: account.platform_avatar_url,
  }))
  return <CardAvatars rows={rows} size={32} max={3} vertical />
}

/**
 * With the accounts known, their faces are the avatar column, so the header
 * reads only "3 channels"; else "Multi-channel post [3 CHANNELS]". The badge must stay readable: on a narrow
 * card (a Drafts grid card whose header also holds the action icons) the title
 * truncated to "M." and the badge was clipped to "3 ACCOUN", so below the
 * `@container` (the card's header row, ContentCard) only the badge shows, as
 * the icon and the count, with the full count for screen readers.
 */
export function MultiAccountLabel({ accountCount, accounts = [] }: { accountCount: number; accounts?: StudioAccountRef[] }) {
  const { formatMessage } = useIntl()
  const countLabel = formatMessage({ id: "composer.account.count_badge", defaultMessage: "{count, plural, one {# channel} other {# channels}}" }, { count: accountCount })
  if (accounts.length > 1) {
    return (
      <span className="shrink-0 font-medium text-muted-foreground" data-testid="multi-account-label">{countLabel}</span>
    )
  }
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 font-semibold text-foreground">
      <span className="hidden truncate @min-[28rem]:inline">{formatMessage({ id: "composer.account.multi_account_post", defaultMessage: "Multi-channel post" })}</span>
      <span className="shrink-0 bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
        <span className="hidden @min-[28rem]:inline">{countLabel}</span>
        <span className="inline-flex items-center gap-0.5 @min-[28rem]:hidden" aria-hidden="true">
          <Users className="size-3" />
          {accountCount}
        </span>
        <span className="sr-only @min-[28rem]:hidden">{countLabel}</span>
      </span>
    </span>
  )
}

export function MultiAccountCopyBanner({
  accountCount,
  customizedCount,
  disabled,
  onEdit,
  title,
  description,
}: {
  accountCount: number
  customizedCount: number
  disabled?: boolean
  onEdit?: () => void
  title?: string
  description?: string
}) {
  const { formatMessage } = useIntl()
  return (
    <div className="flex items-center justify-between gap-2 rounded-md border border-border bg-muted/30 px-2.5 py-2">
      <div className="min-w-0">
        <p className="text-xs font-medium text-foreground">
          {title ?? formatMessage({ id: "composer.confirm.original_copy", defaultMessage: "Shared text" })}
        </p>
        <p className="text-[11px] text-muted-foreground">
          {description ?? (customizedCount >= accountCount
            ? formatMessage({ id: "composer.account.copy_used_by_none", defaultMessage: "Each channel has its own version" })
            : customizedCount > 0
            ? formatMessage(
              { id: "composer.account.copy_used_by_some", defaultMessage: "Used by {used} of {total} channels · {customized} customized" },
              { used: accountCount - customizedCount, total: accountCount, customized: customizedCount },
            )
            : formatMessage(
              { id: "composer.account.copy_used_by_all", defaultMessage: "Used by all {total} channels" },
              { total: accountCount },
            ))}
        </p>
      </div>
      {onEdit && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={disabled}
          onClick={(event) => {
            event.stopPropagation()
            onEdit()
          }}
          className="h-7 shrink-0 gap-1.5 px-2 text-xs"
        >
          <Pencil className="size-3" />
          {formatMessage({ id: "composer.account.edit_versions", defaultMessage: "Edit versions" })}
        </Button>
      )}
    </div>
  )
}
