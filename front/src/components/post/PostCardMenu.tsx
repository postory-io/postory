"use client"

import {
  Archive,
  ArrowLeft,
  CalendarX2,
  Copy,
  Globe,
  Link2,
  MessageSquare,
  Pencil,
  Send,
  Trash2,
} from "lucide-react"
import { useIntl } from "react-intl"
import type { PostCardActions } from "@/components/post/usePostCardActions"
import { PostCardMoreMenu, PostCardTopActions, useDuplicatePost, type PostCardMenuItem } from "@/components/post/PostCardMoreMenu"
import type { PostCardActionModel, PostCardMenuAction } from "@/components/post/postCardActions"
import { LuGhost } from "@/components/ui/reactIconsSubset"
import type { Post } from "@/types/post"
import { useAccessState } from "@/hooks/useAccessState"
import { openPostInChat } from "@/lib/openPostInChat"
import { useCopyPostLink } from "@/components/post/open-in-chat/useCopyPostLink"
import { useState } from "react"
import { FeatureOnSiteDialog, useShowcaseCurator } from "@/components/showcase/FeatureOnSite"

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
      <PostCardMoreMenu order={menu} items={items} publishedPostId={post.id} stop={{ postId: post.id }} />
      {featuring && curator && (
        <FeatureOnSiteDialog target={{ kind: "post", postId: post.id, content: post.content ?? "" }}
          curatorToken={curator.curatorToken} onClose={() => setFeaturing(false)} />
      )}
    </>
  )
}
