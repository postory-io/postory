"use client"

import type { MouseEvent, ReactNode } from "react"
import { useIntl } from "react-intl"
import { BookmarkPlus, Loader2, MoreVertical, Send, Trash2 } from "lucide-react"
import { MdOutlineEditCalendar } from "@/components/ui/reactIconsSubset"
import { Hint, Tooltip, TooltipTrigger, TooltipContent } from "@/components/ui/tooltip"
import {
  ResponsiveDropdown,
  ResponsiveDropdownTrigger,
  ResponsiveDropdownContent,
} from "@/components/ui/responsive-dropdown"
import { Button } from "@/components/ui/button"
import { PostToAccountItems } from "@/components/post/PostToAccount"
import type { ConnectorResponse } from "@/types/connector"
import type { SessionPostPlacingActions } from "@/types/session"
import { platformLabel, accountLabel } from "@/lib/platformNames"
import { isPublishableNetwork } from "@/lib/networkLimits"
import { useNetworks } from "@/contexts/NetworksContext"

// The chat card names X in full in its posting menu ("X/Twitter"; the drafts card says "X").
const sessionPlatformLabel = (platform: string) => platformLabel(platform, platform)

/**
 * SessionPostCard's header: add to drafts, schedule, publish picker, remove. With the
 * placing button in the footer (`placingInFooter`, the Studio's "Queue ▾", which also
 * saves a draft and publishes now) it is only the card's "⋯" (`menu`).
 */
export function SessionPostHeaderActions({
  isProcessing,
  connectors,
  hasDeliveryContext,
  activeConnId,
  boundConnectionId,
  onAddToDrafts,
  isAddingToPost,
  showSchedule,
  isCreatingForSchedule,
  onScheduleClick,
  onRemove,
  canPostToSocial,
  onPickConnector,
  publishAll,
  placingInFooter = false,
  menu,
}: {
  isProcessing: boolean
  connectors: ConnectorResponse[]
  hasDeliveryContext: boolean
  activeConnId: string | null
  boundConnectionId?: string | null
  onAddToDrafts?: (e: MouseEvent<HTMLButtonElement>) => void
  isAddingToPost: boolean
  showSchedule: boolean
  isCreatingForSchedule: boolean
  onScheduleClick: () => void
  onRemove?: () => void
  canPostToSocial: boolean
  onPickConnector: (connector: ConnectorResponse) => void
  /** A post the chat wrote for several accounts: the send button publishes to all of
   *  them through Edit & Schedule (every account ticked, its own confirm), never to one. */
  publishAll?: { count: number; onClick: () => void }
  /** The footer's placing button places the post (Queue ▾): the header is its "⋯" (`menu`) alone. */
  placingInFooter?: boolean
  /** The card's "⋯" with the placing button in the footer. */
  menu?: ReactNode
}) {
  const { formatMessage } = useIntl()
  // Publish now only to an account on a network the user may post to (their catalog's);
  // `useNetworks` re-renders once the catalog lands.
  useNetworks()
  const postable = connectors.filter((c) => isPublishableNetwork(c.platform))
  const removeLabel = formatMessage({ id: "post_studio.header.remove", defaultMessage: "Remove post" })
  // The posting overflow menu (a ⋮ dropdown) only appears when no account is
  // bound. When it's shown it must stay last, with the remove/trash button right
  // before it; otherwise the trash is the last header action.
  const hasPostingKebab =
    canPostToSocial && connectors.length > 0 && !hasDeliveryContext &&
    !connectors.find((c) => c.id === activeConnId)
  // While the agent's turn runs the card's buttons are shut and say why.
  const waitReason = formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" })
  const removeButton = onRemove ? (
    <Hint content={isProcessing ? waitReason : removeLabel}>
      <Button
        aria-label={removeLabel}
        variant="ghost"
        size="icon-xs"
        disabled={isProcessing}
        onClick={(e) => {
          e.stopPropagation()
          onRemove()
        }}
        className="text-muted-foreground hover:text-block-text"
      >
        <Trash2 className="size-4" />
      </Button>
    </Hint>
  ) : null

  // The Studio card: its one "⋯" (`PostCardMoreMenu`) — Open in editor, Ghost post,
  // a sent post's own rows, Delete with Undo; the placing button sits in its footer.
  if (placingInFooter) return <>{menu}</>

  return (
    <>
      {onAddToDrafts && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              data-testid="session-post-add-to-drafts"
              aria-label={formatMessage({ id: "post_studio.header.add_to_drafts", defaultMessage: "Add to drafts" })}
              variant="ghost"
              size="icon-xs"
              disabled={isProcessing || isAddingToPost}
              onClick={onAddToDrafts}
              className="text-muted-foreground hover:text-foreground"
            >
              {isAddingToPost ? <Loader2 className="size-4 animate-spin" /> : <BookmarkPlus className="size-4" />}
            </Button>
          </TooltipTrigger>
          <TooltipContent>{formatMessage({ id: "post_studio.header.add_to_drafts", defaultMessage: "Add to drafts" })}</TooltipContent>
        </Tooltip>
      )}
      {showSchedule && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              aria-label={formatMessage({ id: "post_studio.header.edit_schedule", defaultMessage: "Edit & Schedule" })}
              variant="ghost"
              size="icon-xs"
              disabled={isProcessing || isCreatingForSchedule}
              onClick={(e) => {
                e.stopPropagation()
                onScheduleClick()
              }}
              className="text-muted-foreground hover:text-foreground"
            >
              {isCreatingForSchedule ? <Loader2 className="size-4 animate-spin" /> : <MdOutlineEditCalendar className="size-[18px]" />}
            </Button>
          </TooltipTrigger>
          <TooltipContent>{formatMessage({ id: "post_studio.header.edit_schedule", defaultMessage: "Edit & Schedule" })}</TooltipContent>
        </Tooltip>
      )}
      {hasPostingKebab && removeButton}
      {canPostToSocial && postable.length > 0 && (() => {
        if (hasDeliveryContext) return null
        // With an account already bound (post's own selection or the chat's
        // active account), skip the account picker: a direct publish button
        // (same as the calendar cards) opens the existing "Post to @username?"
        // confirmation for that account.
        const selectedConnector = postable.find((c) => c.id === activeConnId)
        if (selectedConnector && publishAll) {
          const label = formatMessage({ id: "post_studio.header.publish_to_all", defaultMessage: "{count, plural, one {Publish to # channel…} other {Publish to # channels…}}" }, { count: publishAll.count })
          return (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  aria-label={label}
                  data-testid="session-post-publish-all"
                  variant="ghost"
                  size="icon-xs"
                  disabled={isProcessing}
                  onClick={(e) => {
                    e.stopPropagation()
                    publishAll.onClick()
                  }}
                  className="text-muted-foreground hover:text-foreground"
                >
                  <Send className="size-4" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>{label}</TooltipContent>
            </Tooltip>
          )
        }
        if (selectedConnector) {
          return (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  aria-label={formatMessage({ id: "post_studio.header.post_to", defaultMessage: "Post to {username}" }, { username: accountLabel(selectedConnector) })}
                  variant="ghost"
                  size="icon-xs"
                  disabled={isProcessing}
                  onClick={(e) => {
                    e.stopPropagation()
                    onPickConnector(selectedConnector)
                  }}
                  className="text-muted-foreground hover:text-foreground"
                >
                  <Send className="size-4" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>{formatMessage({ id: "post_studio.header.post_to", defaultMessage: "Post to {username}" }, { username: accountLabel(selectedConnector) })}</TooltipContent>
            </Tooltip>
          )
        }
        return (
          <ResponsiveDropdown>
            <ResponsiveDropdownTrigger asChild>
              <Button
                aria-label={formatMessage({ id: "post_studio.header.more_posting", defaultMessage: "More posting options" })}
                variant="ghost"
                size="icon-xs"
                disabled={isProcessing}
                onClick={(e) => e.stopPropagation()}
                className="text-muted-foreground hover:text-foreground"
              >
                <MoreVertical className="size-4" />
              </Button>
            </ResponsiveDropdownTrigger>
            <ResponsiveDropdownContent align="end">
              <PostToAccountItems
                connectors={postable}
                preferredConnectionId={boundConnectionId}
                labelFor={sessionPlatformLabel}
                onPick={onPickConnector}
              />
            </ResponsiveDropdownContent>
          </ResponsiveDropdown>
        )
      })()}
      {!hasPostingKebab && removeButton}
    </>
  )
}

/** Studio: the card's placing button ("Queue ▾"), drawn by the page from the card's own actions. */
export function SessionPostPlacing({ render, ...actions }: SessionPostPlacingActions & {
  render: (actions: SessionPostPlacingActions) => ReactNode
}) {
  return <>{render(actions)}</>
}
