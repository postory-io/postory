"use client"

import {
  Archive,
  ArrowLeft,
  CalendarX2,
  Copy,
  Globe,
  Link2,
  Loader2,
  MessageSquare,
  MoreVertical,
  Pencil,
  Send,
  Trash2,
} from "lucide-react"
import { MdOutlineEditCalendar } from "@/components/ui/reactIconsSubset"
import { useIntl } from "react-intl"
import { Tooltip, TooltipTrigger, TooltipContent } from "@/components/ui/tooltip"
import {
  ResponsiveDropdown,
  ResponsiveDropdownTrigger,
  ResponsiveDropdownContent,
  ResponsiveDropdownItem,
} from "@/components/ui/responsive-dropdown"
import { Button } from "@/components/ui/button"
import { PostToAccountItems } from "@/components/post/PostToAccount"
import { ViaAiAppChip } from "@/components/post/ViaAiAppChip"
import { platformLabel } from "@/components/post/scheduleRowInsight"
import type { PostCardActions } from "@/components/post/usePostCardActions"
import { PostCardMoreMenu, PostCardTopActions, useDuplicatePost, type PostCardMenuItem } from "@/components/post/PostCardMoreMenu"
import type { PostCardActionModel, PostCardMenuAction } from "@/components/post/postCardActions"
import { LuGhost } from "@/components/ui/reactIconsSubset"
import type { Post, PostStatus } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import { accountLabel } from "@/lib/platformNames"
import { useAccessState } from "@/hooks/useAccessState"
import { openPostInChat } from "@/lib/openPostInChat"
import { useCopyPostLink } from "@/components/post/open-in-chat/useCopyPostLink"
import { useState } from "react"
import { FeatureOnSiteDialog, useShowcaseCurator } from "@/components/showcase/FeatureOnSite"

/**
 * Single overflow menu: account picker (when no account is chosen) plus the
 * secondary post actions.
 */
export function PostCardOverflowMenu({
  post,
  connectors,
  showPostingInMenu,
  canCustomize,
  editedContent,
  actions,
}: {
  post: Post
  connectors: ConnectorResponse[]
  showPostingInMenu: boolean
  canCustomize: boolean
  editedContent: string
  actions: PostCardActions
}) {
  const intl = useIntl()
  return (
    <ResponsiveDropdown>
      <ResponsiveDropdownTrigger asChild>
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={intl.formatMessage({ id: "posts.card.more_actions", defaultMessage: "More actions" })}
          className="text-muted-foreground hover:text-foreground"
        >
          <MoreVertical className="size-4" />
        </Button>
      </ResponsiveDropdownTrigger>
      <ResponsiveDropdownContent align="end">
        {showPostingInMenu && (
          <PostToAccountItems
            connectors={connectors}
            preferredConnectionId={post.socialConnectionId}
            labelFor={platformLabel}
            itemDisabled={!editedContent.trim()}
            onPick={actions.handleConfirmConnector}
          />
        )}
        {canCustomize && (
          <ResponsiveDropdownItem onClick={() => openPostInChat({ postId: post.id, source: "list_menu" })}>
            <span className="flex items-center gap-2">
              <MessageSquare className="size-4" />
              {intl.formatMessage({ id: "posts.open_in_chat.title", defaultMessage: "Open in chat" })}
            </span>
          </ResponsiveDropdownItem>
        )}
      </ResponsiveDropdownContent>
    </ResponsiveDropdown>
  )
}

/** PostCard's header actions: link mode, or the status moves + publish + menu. */
export function PostCardHeaderActions({
  post,
  currentStatus,
  connectors,
  onLink,
  linking,
  linkTooltip,
  editedContent,
  hasDeliveryContext,
  publishing = false,
  activeConnectionId,
  publishAllCount,
  saveThread,
  actions,
  hideSource = false,
}: {
  /** The card shows where the post came from already (the posts list's source strip). */
  hideSource?: boolean
  post: Post
  currentStatus: PostStatus
  connectors: ConnectorResponse[]
  onLink?: () => void
  linking: boolean
  linkTooltip?: string
  editedContent: string
  hasDeliveryContext: boolean
  /** A Publish now still out (a thread waiting on its next part too): no Edit & Schedule — the server refuses a second copy. */
  publishing?: boolean
  activeConnectionId: string | null
  /** A draft for several accounts: the send button opens Edit & Schedule with all of
   *  them under Publish now (its own confirm), never posts to one and archives the rest. */
  publishAllCount?: number
  saveThread: () => Promise<boolean>
  actions: PostCardActions
}) {
  const intl = useIntl()
  if (onLink) {
    // Link-mode: a single pick button is the only header action. Clicking it
    // hands this post to the caller (e.g. the calendar's post picker).
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            variant="ghost"
            size="icon-xs"
            onClick={onLink}
            disabled={linking}
            className="text-muted-foreground hover:text-foreground"
          >
            {linking ? (
              <Loader2 className="size-4 animate-spin" />
            ) : (
              <Link2 className="size-4" />
            )}
          </Button>
        </TooltipTrigger>
        <TooltipContent>
          {linkTooltip ?? intl.formatMessage({ id: "posts.card.select_post", defaultMessage: "Select this post" })}
        </TooltipContent>
      </Tooltip>
    )
  }

  const canPost = currentStatus !== "archived" && connectors.length > 0 && !hasDeliveryContext
  // With an account already selected on the post, a direct publish button
  // (like the calendar cards) skips the picker; otherwise the account picker
  // lives inside the overflow menu below.
  const selectedConnector = canPost
    ? connectors.find((c) => c.id === activeConnectionId)
    : undefined
  const canCustomize = currentStatus === "draft"
  // A Published tab card (publishedAt is set only there): the post went out, so
  // it never goes back to Drafts — it would stay on Published as a draft.
  const wentOut = !!post.publishedAt
  const deleteLabel = intl.formatMessage({ id: "posts.card.delete_permanently", defaultMessage: "Delete permanently" })
  const archiveLabel = intl.formatMessage({ id: "posts.card.move_to_archive", defaultMessage: "Move to Archive" })
  // "Cancel schedule" while a delivery still goes out (the calendar card's name), else "Move to Drafts".
  const toDraftsLabel = actions.cancelsSchedule
    ? intl.formatMessage({ id: "calendar.post_actions.cancel_schedule", defaultMessage: "Cancel schedule" })
    : intl.formatMessage({ id: "calendar.post_actions.move_to_drafts", defaultMessage: "Move to Drafts" })
  const backToDraftLabel = intl.formatMessage({ id: "posts.card.back_to_draft", defaultMessage: "Back to Draft" })
  const scheduleLabel = intl.formatMessage({ id: "posts.card.edit_schedule", defaultMessage: "Edit & Schedule" })
  const postToLabel = selectedConnector && publishAllCount
    ? intl.formatMessage(
        { id: "posts.card.publish_to_all", defaultMessage: "{count, plural, one {Publish to # channel…} other {Publish to # channels…}}" },
        { count: publishAllCount },
      )
    : selectedConnector
    ? intl.formatMessage(
        { id: "posts.card.post_to", defaultMessage: "Post to {username}" },
        { username: accountLabel(selectedConnector) },
      )
    : ""
  const showPostingInMenu = canPost && !selectedConnector
  // Remove/archive button — sits right before the overflow menu (or last
  // when there is no menu, e.g. archived posts). A Scheduled card gets the
  // Drafts tab's trash too, so a post whose delivery was cancelled leaves in
  // one step instead of via Cancel schedule; a delivery that could still fire
  // gets handleStatusChange's "Cancel deliveries & archive" confirm first.
  const removeButton = currentStatus === "archived" ? (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon-xs"
          onClick={() => actions.setShowDeleteWarning(true)}
          aria-label={deleteLabel}
          className="text-muted-foreground hover:text-block-text"
        >
          <Trash2 className="size-4" />
        </Button>
      </TooltipTrigger>
      <TooltipContent>{deleteLabel}</TooltipContent>
    </Tooltip>
  ) : currentStatus === "draft" || currentStatus === "scheduled" ? (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon-xs"
          onClick={() => actions.handleStatusChange("archived")}
          aria-label={archiveLabel}
          className="text-muted-foreground hover:text-block-text"
        >
          <Trash2 className="size-4" />
        </Button>
      </TooltipTrigger>
      <TooltipContent>{archiveLabel}</TooltipContent>
    </Tooltip>
  ) : null

  return (
    <>
      {!hideSource && (
        <ViaAiAppChip createdVia={post.createdVia} clientKind={post.mcpClientKind} clientLabel={post.mcpClientLabel} />
      )}

      {currentStatus === "scheduled" && !wentOut && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon-xs"
              onClick={actions.handleCancelScheduleClick}
              aria-label={toDraftsLabel}
              className="text-muted-foreground hover:text-foreground"
            >
              {actions.cancelsSchedule ? <CalendarX2 className="size-4" /> : <ArrowLeft className="size-4" />}
            </Button>
          </TooltipTrigger>
          <TooltipContent>{toDraftsLabel}</TooltipContent>
        </Tooltip>
      )}

      {currentStatus === "archived" && !wentOut && (
        <>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon-xs"
                onClick={() => actions.handleStatusChange("draft")}
                aria-label={backToDraftLabel}
                className="text-muted-foreground hover:text-foreground"
              >
                <ArrowLeft className="size-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>{backToDraftLabel}</TooltipContent>
          </Tooltip>
        </>
      )}

      {currentStatus === "draft" && !publishing && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon-xs"
              onClick={async () => { if (await saveThread()) actions.setIsScheduleOpen(true) }}
              aria-label={scheduleLabel}
              className="text-muted-foreground hover:text-foreground"
            >
              <MdOutlineEditCalendar className="size-[17px]" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{scheduleLabel}</TooltipContent>
        </Tooltip>
      )}

      {canPost && selectedConnector && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon-xs"
              disabled={!editedContent.trim()}
              onClick={async () => {
                if (!publishAllCount) actions.handleConfirmConnector(selectedConnector)
                else if (await saveThread()) actions.setIsScheduleOpen(true, true)
              }}
              aria-label={postToLabel}
              className="text-muted-foreground hover:text-foreground"
            >
              <Send className="size-4" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{postToLabel}</TooltipContent>
        </Tooltip>
      )}

      {removeButton}

      {(showPostingInMenu || canCustomize) && (
        <PostCardOverflowMenu
          post={post}
          connectors={connectors}
          showPostingInMenu={showPostingInMenu}
          canCustomize={canCustomize}
          editedContent={editedContent}
          actions={actions}
        />
      )}

      {/* The Published tab's cards (publishedAt is set only there): duplicate, stats, delete from the platforms. */}
      {wentOut && <PostCardListMenu post={post} order={{ main: ["duplicate", "copy_link", "published"], end: [] }} actions={actions} triggerClassName="size-6" />}
    </>
  )
}

/**
 * The posts list's card's and Compact row's "⋯": the shared
 * `PostCardMoreMenu` with the list's rows — Open in editor, Publish now, Duplicate, Ghost
 * post (Threads), a post that went out's own rows, then Cancel schedule or Move
 * to Drafts, Move to Archive, and in the Archive Back to Draft and Delete
 * permanently. The card's `top` ones (Open in editor, Move to Archive or Delete
 * permanently) are icon buttons before it; the "⋯" shows only
 * when rows are left for it. Copy and Recreate are the card's quick buttons; the
 * primary (Queue, Reschedule, Retry) its own.
 */
export function PostCardListMenu({
  post,
  order,
  top = [],
  actions,
  publishNow,
  ghost,
  triggerClassName,
}: {
  post: Post
  order: PostCardActionModel["menu"]
  /** The card's top icon buttons (`postCardActions().top`); a Compact row has none. */
  top?: PostCardActionModel["top"]
  actions: PostCardActions
  /** Publish now… (`actions.publishNow`); absent while it cannot go out (empty, no channel, on its way). */
  publishNow?: () => void
  /** The card's ghost toggle (Threads); none on a Compact row. */
  ghost?: { on: boolean; disabledReason: string | null; onChange: (value: boolean) => void }
  triggerClassName?: string
}) {
  const intl = useIntl()
  const { duplicate } = useDuplicatePost(post.id)
  const link = useCopyPostLink()
  // A view-mode account publishes nothing: the plans open instead, as from the primary's ▾.
  const { planFirst } = useAccessState()
  // A curator of the site's examples: its posts can be featured on the site.
  const curator = useShowcaseCurator()
  const [featuring, setFeaturing] = useState(false)
  const menu = curator ? { main: [...order.main, "feature" as const], end: order.end } : order
  const items: Partial<Record<PostCardMenuAction, PostCardMenuItem>> = {
    feature: {
      icon: <Globe className="size-3.5" />,
      label: intl.formatMessage({ id: "showcase.feature.button", defaultMessage: "Feature on site" }),
      onClick: () => setFeaturing(true),
    },
    open: {
      icon: <Pencil className="size-3.5" />,
      label: intl.formatMessage({ id: "posts.card.open_in_editor", defaultMessage: "Open in editor" }),
      onClick: () => actions.setIsScheduleOpen(true),
    },
    ...(publishNow ? {
      publish_now: {
        icon: <Send className="size-3.5" />,
        label: intl.formatMessage({ id: "posts.card.publish_now_menu", defaultMessage: "Publish now…" }),
        onClick: () => { if (!planFirst()) publishNow() },
      },
    } : {}),
    open_in_chat: {
      icon: <MessageSquare className="size-3.5" />,
      label: intl.formatMessage({ id: "posts.open_in_chat.title", defaultMessage: "Open in chat" }),
      onClick: () => openPostInChat({ postId: post.id, source: "list_menu" }),
    },
    copy_link: {
      icon: <Link2 className="size-3.5" />,
      label: link.label,
      hint: link.hint,
      onClick: () => void link.copy(post.id),
    },
    duplicate: {
      icon: <Copy className="size-3.5" />,
      label: intl.formatMessage({ id: "calendar.card_menu.duplicate", defaultMessage: "Duplicate" }),
      onClick: () => void duplicate(),
    },
    ...(ghost ? {
      ghost: {
        icon: <LuGhost className="size-3.5" />,
        label: intl.formatMessage({ id: "posts.card.ghost_post", defaultMessage: "Ghost post" }),
        checked: ghost.on,
        disabledReason: ghost.on ? null : ghost.disabledReason,
        onClick: () => ghost.onChange(!ghost.on),
      },
    } : {}),
    to_drafts: {
      // "Cancel schedule" while a delivery still goes out (the calendar card's name).
      icon: actions.cancelsSchedule ? <CalendarX2 className="size-3.5" /> : <ArrowLeft className="size-3.5" />,
      label: actions.cancelsSchedule
        ? intl.formatMessage({ id: "calendar.post_actions.cancel_schedule", defaultMessage: "Cancel schedule" })
        : intl.formatMessage({ id: "calendar.post_actions.move_to_drafts", defaultMessage: "Move to Drafts" }),
      onClick: actions.handleCancelScheduleClick,
    },
    restore: {
      icon: <ArrowLeft className="size-3.5" />,
      label: intl.formatMessage({ id: "posts.card.back_to_draft", defaultMessage: "Back to Draft" }),
      onClick: () => void actions.handleStatusChange("draft"),
    },
    archive: {
      icon: <Archive className="size-3.5" />,
      // At the top it is the card's remove, a trash can as on the editor's card.
      topIcon: <Trash2 />,
      label: intl.formatMessage({ id: "posts.card.move_to_archive", defaultMessage: "Move to Archive" }),
      onClick: () => void actions.handleStatusChange("archived"),
    },
    delete_permanently: {
      icon: <Trash2 className="size-3.5" />,
      label: intl.formatMessage({ id: "posts.card.delete_permanently", defaultMessage: "Delete permanently" }),
      onClick: () => actions.setShowDeleteWarning(true),
      danger: true,
    },
  }
  return (
    <>
      <PostCardTopActions order={top} items={items} />
      <PostCardMoreMenu order={menu} items={items} publishedPostId={post.id} triggerClassName={triggerClassName} />
      {featuring && curator && (
        <FeatureOnSiteDialog target={{ kind: "post", postId: post.id, content: post.content ?? "" }}
          curatorToken={curator.curatorToken} onClose={() => setFeaturing(false)} />
      )}
    </>
  )
}
