"use client"

import { Eye, FileText, Link2, MessageSquare, PenLine, X } from "lucide-react"
import { useIntl } from "react-intl"
import { Button, buttonVariants } from "@/components/ui/button"
import { DialogTitle } from "@/components/ui/dialog"
import { SharePreviewButton } from "@/components/share/SharePreviewButton"
import { ClientReviewButton } from "@/components/review/ClientReviewButton"
import type { ClientReviewSummary } from "@/services/postReview"
import { TITLE_CLASS } from "@/components/layout/topbar/AppTopBar"
import { BAR_CONTROL_CLASS } from "@/components/layout/topbar/controlSize"
import { cn } from "@/lib/utils"
import { Hint } from "@/components/ui/tooltip"
import { useCopyPostLink } from "@/components/post/open-in-chat/useCopyPostLink"
import type { ComposerOpenInChat } from "@/components/post/useComposerOpenInChat"
import type { ComposerView } from "@/components/post/composerContext"
import { StartFromSet } from "@/components/sets/ComposerSets"

/**
 * The composer's header, in the app's top bar look (64px, its title type, its
 * control size): the title on the left; on the right a phone's Preview
 * toggle, Share preview and Request approval (labelled) once the post exists, Open in chat, Copy link, Start from a set (a new
 * post, when the user has Sets), Pick existing (from the calendar), and close. Move to archive lives in the footer's split menu:
 * two bare icons beside close read as one cluster of unknowns.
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
  return (
    <header
      data-testid="composer-header"
      className={cn(
        "flex h-16 shrink-0 items-center gap-2 border-b border-line2 bg-panel px-4 pt-[env(safe-area-inset-top)] md:pt-0",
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
        {/* A read-only preview link once the post is saved (not a Studio shadow, nor
            the background draft a first upload makes: it holds one channel and the
            text of that moment). The link shows the saved post, so unsaved edits say so. */}
        {isEditMode && draftPostId && !sessionId && (
          <SharePreviewButton
            postId={draftPostId}
            unsaved={hasPendingEdits}
            withLabel
            className={cn(buttonVariants({ variant: "outline", size: "sm" }), "gap-1.5 max-sm:size-11 max-sm:px-0 sm:h-9")}
          />
        )}
        {/* The same saved post goes to a client for approval: their answer and
            comments come back here, the trigger saying the status. */}
        {isEditMode && draftPostId && !sessionId && reviewable && (
          <ClientReviewButton
            postId={draftPostId}
            summary={clientReview}
            onChange={onClientReviewChange}
            unsaved={hasPendingEdits}
            withLabel
            className={cn(buttonVariants({ variant: "outline", size: "sm" }), "gap-1.5 max-sm:size-11 max-sm:px-0 sm:h-9")}
          />
        )}
        {canChat && (
          <Hint content={openInChat.blockedReason}>
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5 max-sm:size-11 max-sm:px-0"
              data-testid="composer-open-in-chat"
              disabled={isBusy || !!openInChat.blockedReason}
              onClick={() => { void openInChat.start("post_window") }}
            >
              <MessageSquare className="size-4" aria-hidden="true" />
              <span className="max-sm:sr-only">
                {intl.formatMessage({ id: "posts.open_in_chat.title", defaultMessage: "Open in chat" })}
              </span>
            </Button>
          </Hint>
        )}
        {isEditMode && draftPostId && !sessionId && !setMode && initialPost?.status !== "archived" && (
          <Hint content={link.hint}>
            <Button
              variant="outline"
              size="icon-sm"
              className="max-sm:size-11"
              data-testid="composer-copy-link"
              aria-label={link.label}
              onClick={() => { void link.copy(draftPostId) }}
            >
              <Link2 className="size-4" />
            </Button>
          </Hint>
        )}
        <StartFromSet c={c} />
        {!isEditMode && onPickExistingPost ? (
          <Button variant="outline" size="sm" onClick={handlePickExistingPost} disabled={isBusy} className="gap-1.5">
            <FileText className="size-4" aria-hidden="true" />
            {/* The words stay for a screen reader on a phone, where only the icon shows. */}
            <span className="max-sm:sr-only">
              {intl.formatMessage({ id: "composer.header.pick_existing", defaultMessage: "Pick existing" })}
            </span>
          </Button>
        ) : null}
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
