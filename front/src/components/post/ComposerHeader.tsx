"use client"

import { useState } from "react"
import { Eye, FileText, Link2, MessageSquare, MoreHorizontal, PenLine, X } from "lucide-react"
import { useIntl } from "react-intl"
import { Button, buttonVariants } from "@/components/ui/button"
import { DialogTitle } from "@/components/ui/dialog"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { SharePreviewButton } from "@/components/share/SharePreviewButton"
import { ClientReviewButton } from "@/components/review/ClientReviewButton"
import type { ClientReviewSummary } from "@/services/postReview"
import { TITLE_CLASS } from "@/components/layout/topbar/AppTopBar"
import { BAR_CONTROL_CLASS } from "@/components/layout/topbar/controlSize"
import { cn } from "@/lib/utils"
import { Hint } from "@/components/ui/tooltip"
import { useIsMobile } from "@/hooks/useIsMobile"
import { useCopyPostLink } from "@/components/post/open-in-chat/useCopyPostLink"
import type { ComposerOpenInChat } from "@/components/post/useComposerOpenInChat"
import type { ComposerView } from "@/components/post/composerContext"
import { StartFromSet } from "@/components/sets/ComposerSets"

/**
 * The composer's header, in the app's top bar look (64px, its title type, its
 * control size, a 36px square for each icon on a phone): the title on the left; on the right a phone's Preview
 * toggle, Share preview and Request approval (labelled) once the post exists, Open in chat, Copy link, Start from a set (a new
 * post, when the user has Sets), Pick existing (from the calendar), and close. Move to archive lives in the footer's split menu:
 * two bare icons beside close read as one cluster of unknowns. On a phone everything between Preview and close
 * is one "More actions" panel, each action by its name: a panel, not a menu, so the panels Share preview and Request
 * approval open stay with it.
 */
export function ComposerHeader({
  c,
  clientReview,
  onClientReviewChange,
  openInChat,
}: {
  c: ComposerView
  /** The post's client review as the composer knows it. */
  clientReview?: ClientReviewSummary | null
  onClientReviewChange?: (summary: ClientReviewSummary | null) => void
  openInChat: ComposerOpenInChat
}) {
  const intl = useIntl()
  const {
    isEditMode, isBusy, handleCancelCreate, draftPostId, sessionId, hasPendingEdits,
    onPickExistingPost, handlePickExistingPost, phoneView, setPhoneView, initialPost, setMode,
  } = c
  // The server takes a review request only for a draft or scheduled post
  // (post_review/requests.py _REVIEWABLE_STATUSES): a published or archived one
  // would only get a 409.
  const reviewable = initialPost?.status === "draft" || initialPost?.status === "scheduled"
  const link = useCopyPostLink()
  // A chat works on a post that can still change; a Set is no post.
  const canChat = !setMode && (!isEditMode || !!sessionId || reviewable)
  const previewing = phoneView === "preview"
  const isMobile = !!useIsMobile()
  const [moreOpen, setMoreOpen] = useState(false)
  const canShare = isEditMode && !!draftPostId && !sessionId
  const canCopyLink = canShare && !setMode && initialPost?.status !== "archived"
  const canPick = !isEditMode && !!onPickExistingPost
  // A row of the phone's panel shows its words, whatever the control does with them in the bar.
  const actionClass = isMobile
    ? "h-10 w-full justify-start gap-2 px-3 max-sm:[&>span]:not-sr-only"
    : "gap-1.5"
  const linkClass = cn(buttonVariants({ variant: isMobile ? "ghost" : "outline", size: "sm" }), actionClass, !isMobile && "h-9")
  const actions = (
    <>
      {/* A read-only preview link once the post is saved (not a Studio shadow, nor
          the background draft a first upload makes: it holds one channel and the
          text of that moment). The link shows the saved post, so unsaved edits say so. */}
      {canShare && (
        <SharePreviewButton
          postId={draftPostId}
          unsaved={hasPendingEdits}
          withLabel
          className={linkClass}
        />
      )}
      {/* The same saved post goes to a client for approval: their answer and
          comments come back here, the trigger saying the status. */}
      {canShare && reviewable && (
        <ClientReviewButton
          postId={draftPostId}
          summary={clientReview}
          onChange={onClientReviewChange}
          unsaved={hasPendingEdits}
          withLabel
          className={linkClass}
        />
      )}
      {canChat && (
        <Hint content={openInChat.blockedReason} wrapperClassName={isMobile ? "w-full" : undefined}>
          <Button
            variant={isMobile ? "ghost" : "outline"}
            size="sm"
            className={actionClass}
            data-testid="composer-open-in-chat"
            disabled={isBusy || !!openInChat.blockedReason}
            onClick={() => { setMoreOpen(false); void openInChat.start("post_window") }}
          >
            <MessageSquare className="size-4" aria-hidden="true" />
            <span>
              {intl.formatMessage({ id: "posts.open_in_chat.title", defaultMessage: "Open in chat" })}
            </span>
          </Button>
        </Hint>
      )}
      {canCopyLink && (
        <Hint content={link.hint}>
          <Button
            variant={isMobile ? "ghost" : "outline"}
            size={isMobile ? "sm" : "icon-sm"}
            className={isMobile ? actionClass : undefined}
            data-testid="composer-copy-link"
            aria-label={link.label}
            onClick={() => { setMoreOpen(false); void link.copy(draftPostId) }}
          >
            <Link2 className="size-4" />
            {isMobile && <span>{link.label}</span>}
          </Button>
        </Hint>
      )}
      <StartFromSet c={c} className={actionClass} ghost={isMobile} />
      {canPick ? (
        <Button variant={isMobile ? "ghost" : "outline"} size="sm" onClick={handlePickExistingPost} disabled={isBusy} className={actionClass}>
          <FileText className="size-4" aria-hidden="true" />
          <span>
            {intl.formatMessage({ id: "composer.header.pick_existing", defaultMessage: "Pick existing" })}
          </span>
        </Button>
      ) : null}
    </>
  )
  return (
    <header
      data-testid="composer-header"
      className={cn(
        "flex h-16 short:h-13 shrink-0 items-center gap-2 border-b border-line2 bg-panel px-4 pt-[env(safe-area-inset-top)] md:pt-0",
        BAR_CONTROL_CLASS,
      )}
    >
      <DialogTitle className={cn(TITLE_CLASS, "flex-1")}>
        {isEditMode
          ? intl.formatMessage({ id: "composer.header.title_edit", defaultMessage: "Edit Post" })
          : setMode
            ? intl.formatMessage({ id: "sets.create.title", defaultMessage: "Create Set" })
            : intl.formatMessage({ id: "composer.header.title_create", defaultMessage: "Create Post" })}
      </DialogTitle>
      <div className="flex shrink-0 items-center gap-1">
        <Button
          variant="ghost"
          size="sm"
          className="gap-1.5 lg:hidden"
          data-testid="composer-phone-preview"
          aria-pressed={previewing}
          onClick={() => setPhoneView(previewing ? "editor" : "preview")}
        >
          {previewing ? <PenLine className="size-4" /> : <Eye className="size-4" />}
          {previewing
            ? intl.formatMessage({ id: "composer.header.edit", defaultMessage: "Edit" })
            : intl.formatMessage({ id: "composer.view.preview", defaultMessage: "Preview" })}
        </Button>
        {isMobile ? (canShare || canChat || canPick) && (
          <Popover open={moreOpen} onOpenChange={setMoreOpen}>
            <PopoverTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                data-testid="composer-more"
                aria-label={intl.formatMessage({ id: "posts.card.more_actions", defaultMessage: "More actions" })}
              >
                <MoreHorizontal className="size-5" />
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-64">{actions}</PopoverContent>
          </Popover>
        ) : actions}
        <Button
          variant="ghost"
          size="icon"
          onClick={handleCancelCreate}
          disabled={isBusy}
          data-testid="composer-close"
          aria-label={intl.formatMessage({ id: "composer.header.close", defaultMessage: "Close composer" })}
        >
          <X className="size-5" />
        </Button>
      </div>
    </header>
  )
}
