"use client"

import { PublishPriceNote } from "@/components/post/PublishCostText"
import { TikTokDeclaration } from "@/components/post/TikTokDeclaration"
import { usePublicationPrice } from "@/components/post/usePublicationPrice"
import { publicationCost } from "@/lib/publicationCost"
import type { ComponentProps, ReactNode } from "react"
import { FormattedMessage, useIntl } from "react-intl"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import {
  ResponsiveDropdownItem,
  ResponsiveDropdownSub,
  ResponsiveDropdownSubTrigger,
  ResponsiveDropdownSubContent,
} from "@/components/ui/responsive-dropdown"
import { AccountIdentity, PlatformAvatar } from "@/components/ui/platform-avatar"
import { VerifiedBadge } from "@/components/ui/verified-badge"
import { PlatformBadge } from "@/components/ui/platform-badge"
import type { ConnectorResponse } from "@/types/connector"
import { accountLabel } from "@/lib/platformNames"

/**
 * The "Post to …" account picker items both post cards put in a dropdown: one
 * item for a single account, else a submenu per platform with the preferred
 * account first. Each card names its platforms its own way (`labelFor`).
 */
export function PostToAccountItems({
  connectors,
  preferredConnectionId,
  labelFor,
  itemDisabled,
  onPick,
}: {
  connectors: ConnectorResponse[]
  preferredConnectionId: string | null | undefined
  labelFor: (platform: string) => string
  itemDisabled?: boolean
  onPick: (connector: ConnectorResponse) => void
}) {
  const intl = useIntl()
  if (connectors.length === 1) {
    return (
      <ResponsiveDropdownItem
        onClick={() => onPick(connectors[0])}
        disabled={itemDisabled}
      >
        <span className="flex items-center gap-2">
          <PlatformBadge platform={connectors[0].platform} size={18} />
          {intl.formatMessage(
            { id: "posts.card.post_to", defaultMessage: "Post to {username}" },
            { username: accountLabel(connectors[0]) },
          )}
          <VerifiedBadge type={connectors[0].verified_type} />
        </span>
      </ResponsiveDropdownItem>
    )
  }
  const platforms = Array.from(new Set(connectors.map((c) => c.platform)))
  return (
    <>
      {platforms.map((platform) => {
        const label = labelFor(platform)
        const platformConnectors = [...connectors]
          .filter((c) => c.platform === platform)
          .sort((a, b) => {
            if (a.id === preferredConnectionId) return -1
            if (b.id === preferredConnectionId) return 1
            return 0
          })
        return (
          <ResponsiveDropdownSub key={platform}>
            <ResponsiveDropdownSubTrigger>
              <PlatformBadge platform={platform} size={18} />
              {intl.formatMessage({ id: "posts.card.post_to_platform", defaultMessage: "Post to {platform}" }, { platform: label })}
            </ResponsiveDropdownSubTrigger>
            <ResponsiveDropdownSubContent>
              {platformConnectors.map((connector) => (
                <ResponsiveDropdownItem
                  key={connector.id}
                  onClick={() => onPick(connector)}
                  disabled={itemDisabled}
                >
                  <AccountIdentity
                    platform={connector.platform}
                    avatarUrl={connector.platform_avatar_url}
                    username={connector.platform_username}
                    displayName={connector.platform_display_name}
                    verifiedType={connector.verified_type}
                    size={20}
                  />
                </ResponsiveDropdownItem>
              ))}
            </ResponsiveDropdownSubContent>
          </ResponsiveDropdownSub>
        )
      })}
    </>
  )
}

/** "Post to @handle?" confirmation. `onAction` is the Post button's own click. */
export function PostToAccountDialog({
  connector,
  onClose,
  onAction,
  isLoading = false,
  description,
  rootText,
  partCount = 1,
  isReply = false,
  priceReady = true,
  priceReadFailed = false,
  onRetryPrice,
  branded = false,
}: {
  connector: ConnectorResponse | null
  /** The post is a paid partnership on TikTok (`isBranded`). */
  branded?: boolean
  /** The first post as it goes out to this account: a link in it costs extra on X. */
  rootText?: string
  /** How many posts go out: on X a thread's parts each count. */
  partCount?: number
  isReply?: boolean
  /** Persisted delivery facts must be known before quoting a price. */
  priceReady?: boolean
  priceReadFailed?: boolean
  onRetryPrice?: () => void
  onClose: () => void
  onAction: ComponentProps<typeof AlertDialogAction>["onClick"]
  isLoading?: boolean
  /** What happens after the post goes out, when the card says it its own way. */
  description?: ReactNode
}) {
  const { price, failed, retry } = usePublicationPrice(!!connector)
  const total = price && priceReady ? publicationCost(price, [{
    platform: connector?.platform, parts: [rootText ?? "", ...Array<string>(Math.max(0, partCount - 1)).fill("")], isReply,
  }]) : null
  return (
    <AlertDialog open={!!connector} onOpenChange={(open) => { if (!open && !isLoading) onClose() }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            {connector && (
              <PlatformAvatar
                platform={connector.platform}
                avatarUrl={connector.platform_avatar_url}
                username={connector.platform_username}
                displayName={connector.platform_display_name}
                size={24}
              />
            )}
            <FormattedMessage
              id="posts.card.post_to_confirm_title"
              defaultMessage="Post to {username}?"
              values={{ username: accountLabel(connector) }}
            />
            {connector && <VerifiedBadge type={connector.verified_type} />}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {description ?? (
              <FormattedMessage
                id="posts.card.post_to_confirm_body"
                defaultMessage="Publishes now. You'll find it under Published."
              />
            )}
          </AlertDialogDescription>
          <PublishPriceNote total={total} failed={failed || !!priceReadFailed} onRetry={() => { retry(); onRetryPrice?.() }} />
          {connector?.platform === "tiktok" && <TikTokDeclaration branded={branded} />}
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={isLoading}>
            <FormattedMessage id="posts.card.cancel" defaultMessage="Cancel" />
          </AlertDialogCancel>
          <AlertDialogAction onClick={onAction} disabled={isLoading || total === null}>
            <PlatformBadge platform={connector?.platform} size={18} className="mr-1.5" />
            <FormattedMessage id="posts.card.post" defaultMessage="Post" />
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
