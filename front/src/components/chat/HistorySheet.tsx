"use client"

import * as React from "react"
import { useIntl, type IntlShape } from "react-intl"
import { History, RotateCcw, Loader2, Trash2, ChevronDown, ChevronUp } from "lucide-react"
import { getAiModelIcon } from "@/utils/referenceIcons"
import { Tooltip, TooltipTrigger, TooltipContent, Hint } from "@/components/ui/tooltip"
import { useReferenceData } from "@/hooks/useReferenceData"
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
} from "@/components/ui/sheet"
import { Button } from "@/components/ui/button"
import { studioMutationError } from "@/lib/studioMutationError"
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog"
import { toast } from "sonner"
import { restoreSessionPost, deleteArchivedSessionPost } from "@/services/sessions"
import { restoreNotice } from "@/components/chat/restoredAsDraft"
import type { SessionPost, SessionDetail } from "@/types/session"

function formatRelativeTime(dateString: string | null, intl: IntlShape): string {
  if (!dateString) return intl.formatMessage({ id: "post_studio.history.unknown_time", defaultMessage: "Unknown" })

  const date = new Date(dateString)
  const seconds = Math.floor((Date.now() - date.getTime()) / 1000)

  if (seconds < 60) return intl.formatMessage({ id: "post_studio.history.just_now", defaultMessage: "Just now" })
  if (seconds < 3600)
    return intl.formatMessage({ id: "time_ago.minutes_ago", defaultMessage: "{count}m ago" }, { count: Math.floor(seconds / 60) })
  if (seconds < 86400)
    return intl.formatMessage({ id: "time_ago.hours_ago", defaultMessage: "{count}h ago" }, { count: Math.floor(seconds / 3600) })
  if (seconds < 604800)
    return intl.formatMessage({ id: "time_ago.days_ago", defaultMessage: "{count}d ago" }, { count: Math.floor(seconds / 86400) })

  return date.toLocaleDateString(intl.locale, { month: "short", day: "numeric", year: "numeric" })
}

function formatDateTime(dateString: string | null, locale: string): string {
  if (!dateString) return ""
  return new Date(dateString).toLocaleString(locale, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
}

/* ------------------------------------------------------------------ */
/*  HistorySheetView – pure presentational component (no hooks/API)   */
/* ------------------------------------------------------------------ */

export interface HistorySheetViewProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  archivedPosts: SessionPost[]
  /** Opened by the turn, not the user: non-modal and takes no focus, so the next click and keys reach the chat. */
  peek?: boolean
  /** Model slug → display name mapping */
  modelNames?: Record<string, string>
  onRestore?: (postId: string) => void
  onDelete?: (postId: string) => void
  restoringId?: string | null
  deletingId?: string | null
  error?: string | null
}

export function HistorySheetView({
  open,
  onOpenChange,
  archivedPosts,
  peek = false,
  modelNames,
  onRestore,
  onDelete,
  restoringId = null,
  deletingId = null,
  error = null,
}: HistorySheetViewProps) {
  const intl = useIntl()
  const { formatMessage, locale } = intl
  const [expandedPosts, setExpandedPosts] = React.useState<Set<string>>(new Set())
  const [confirmDeleteId, setConfirmDeleteId] = React.useState<string | null>(null)

  const toggleExpanded = React.useCallback((postId: string) => {
    setExpandedPosts((prev) => {
      const newSet = new Set(prev)
      if (newSet.has(postId)) {
        newSet.delete(postId)
      } else {
        newSet.add(postId)
      }
      return newSet
    })
  }, [])

  const isLoading = restoringId !== null || deletingId !== null

  return (
    <Sheet open={open} onOpenChange={onOpenChange} modal={!peek}>
      <SheetContent
        side="right"
        className="w-full sm:max-w-md overflow-y-auto"
        onOpenAutoFocus={peek ? (event) => event.preventDefault() : undefined}
      >
        <SheetHeader>
          <SheetTitle className="flex items-center gap-2">
            <History className="size-5" />
            {formatMessage({ id: "post_studio.history.title", defaultMessage: "Post History" })}
          </SheetTitle>
          <SheetDescription>
            {formatMessage({ id: "post_studio.history.description", defaultMessage: "View and restore previous versions of your posts" })}
          </SheetDescription>
        </SheetHeader>

        <div className="mt-6 space-y-4">
          {error && (
            <div className="rounded-lg bg-destructive/10 p-3 text-sm text-block-text">
              {error}
            </div>
          )}

          {archivedPosts.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-8 text-center">
              <History className="size-12 text-muted-foreground/50 mb-3" />
              <p className="text-sm text-muted-foreground">
                {formatMessage({ id: "post_studio.history.empty_title", defaultMessage: "No archived posts yet" })}
              </p>
              <p className="text-xs text-muted-foreground mt-1">
                {formatMessage({ id: "post_studio.history.empty_description", defaultMessage: "When you edit or remove posts, previous versions will appear here" })}
              </p>
            </div>
          ) : (
            archivedPosts.map((post) => {
              const isExpanded = expandedPosts.has(post.id)
              const isLongText = post.post.length > 200 || post.post.split('\n').length > 4

              return (
                <div
                  key={post.id}
                  className="rounded-lg border border-border p-4 space-y-3"
                >
                  <div className="relative">
                    <p
                      className={`text-sm whitespace-pre-wrap ${
                        !isExpanded && isLongText ? "line-clamp-4" : ""
                      }`}
                    >
                      {post.post}
                    </p>
                    {isLongText && (
                      <Button
                        variant="ghost"
                        size="sm"
                        className="w-full mt-2 h-7 text-xs text-muted-foreground hover:text-foreground"
                        onClick={() => toggleExpanded(post.id)}
                      >
                        {isExpanded ? (
                          <>
                            <ChevronUp className="size-3 mr-1" />
                            {formatMessage({ id: "post_studio.history.show_less", defaultMessage: "Show less" })}
                          </>
                        ) : (
                          <>
                            <ChevronDown className="size-3 mr-1" />
                            {formatMessage({ id: "post_studio.history.show_more", defaultMessage: "Show more" })}
                          </>
                        )}
                      </Button>
                    )}
                  </div>
                  <div className="flex flex-col gap-2 pt-2 border-t border-border">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                      {post.topicTag && (
                        <span className="flex items-center gap-1 cursor-default">
                          <span className="text-muted-foreground">&gt;</span>
                          <span>{post.topicTag}</span>
                        </span>
                      )}
                      {post.model && (() => {
                        const ModelIcon = getAiModelIcon(post.model);
                        const modelName = modelNames?.[post.model] ?? post.model;
                        return (
                          // No tap-to-open: tapping the row expands it.
                          <Tooltip tapToOpen={false}>
                            <TooltipTrigger asChild>
                              <span className="flex items-center gap-1 cursor-default">
                                <ModelIcon className="size-3.5" />
                                <span>{modelName}</span>
                              </span>
                            </TooltipTrigger>
                            <TooltipContent>{modelName}</TooltipContent>
                          </Tooltip>
                        );
                      })()}
                      <span>{formatMessage({ id: "post_studio.history.archived", defaultMessage: "Archived {time}" }, { time: formatRelativeTime(post.archivedAt, intl) })}</span>
                      {post.updatedAt && (
                        <span>{formatMessage({ id: "post_studio.history.edited", defaultMessage: "Edited {time}" }, { time: formatDateTime(post.updatedAt, locale) })}</span>
                      )}
                    </div>
                    {(onRestore || onDelete) && (
                      <div className="flex items-center gap-2">
                        {onRestore && (
                          <Button
                            variant="outline"
                            size="sm"
                            className="flex-1"
                            onClick={() => onRestore(post.id)}
                            disabled={isLoading}
                          >
                            {restoringId === post.id ? (
                              <>
                                <Loader2 className="size-4 animate-spin mr-1" />
                                {formatMessage({ id: "post_studio.history.restoring", defaultMessage: "Restoring..." })}
                              </>
                            ) : (
                              <>
                                <RotateCcw className="size-4 mr-1" />
                                {formatMessage({ id: "post_studio.history.restore", defaultMessage: "Restore" })}
                              </>
                            )}
                          </Button>
                        )}
                        {onDelete && (
                          <Hint content={formatMessage({ id: "post_studio.history.delete_title", defaultMessage: "Delete permanently" })}>
                            <Button
                              variant="ghost"
                              size="sm"
                              className="text-block-text hover:text-block-text hover:bg-destructive/10"
                              onClick={() => setConfirmDeleteId(post.id)}
                              disabled={isLoading}
                              aria-label={formatMessage({ id: "post_studio.history.delete_label", defaultMessage: "Delete archived post permanently" })}
                            >
                              {deletingId === post.id ? (
                                <Loader2 className="size-4 animate-spin" />
                              ) : (
                                <Trash2 className="size-4" />
                              )}
                            </Button>
                          </Hint>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )
            })
          )}
        </div>
      </SheetContent>
      <AlertDialog open={confirmDeleteId !== null} onOpenChange={(nextOpen) => { if (!nextOpen) setConfirmDeleteId(null) }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{formatMessage({ id: "post_studio.history.confirm_title", defaultMessage: "Delete this version?" })}</AlertDialogTitle>
            <AlertDialogDescription>
              {formatMessage({ id: "post_studio.history.confirm_description", defaultMessage: "This version and its media will be removed from Post History. This can’t be undone." })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{formatMessage({ id: "post_studio.history.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
            <AlertDialogAction
              variant="danger"
              onClick={() => {
                if (confirmDeleteId) onDelete?.(confirmDeleteId)
                setConfirmDeleteId(null)
              }}
            >
              {formatMessage({ id: "post_studio.history.delete", defaultMessage: "Delete" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Sheet>
  )
}

/* ------------------------------------------------------------------ */
/*  HistorySheet – connected wrapper with hooks & API calls           */
/* ------------------------------------------------------------------ */

interface HistorySheetProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  sessionId: string
  archivedPosts: SessionPost[]
  peek?: boolean
  /** None (another user's chat, a read-only view): no Restore or Delete. */
  onRestoreComplete?: (updatedSession: SessionDetail) => void
}

export function HistorySheet({
  open,
  onOpenChange,
  sessionId,
  archivedPosts,
  peek,
  onRestoreComplete,
}: HistorySheetProps) {
  const { formatMessage } = useIntl()
  const { data: refs } = useReferenceData()
  const [restoringId, setRestoringId] = React.useState<string | null>(null)
  const [deletingId, setDeletingId] = React.useState<string | null>(null)
  const [error, setError] = React.useState<string | null>(null)

  const modelNames = React.useMemo(() => {
    const map: Record<string, string> = {}
    if (refs?.aiModels) {
      for (const m of refs.aiModels) {
        map[m.slug] = m.name
      }
    }
    return map
  }, [refs?.aiModels])

  const handleRestore = React.useCallback(
    async (postId: string) => {
      setRestoringId(postId)
      setError(null)

      try {
        const updatedSession = await restoreSessionPost(sessionId, postId)
        onRestoreComplete?.(updatedSession)
        const notice = restoreNotice(updatedSession, formatMessage)
        if (notice) toast.info(notice)
        onOpenChange(false)
      } catch (err) {
        setError(studioMutationError(err, formatMessage({ id: "post_studio.history.restore_failed", defaultMessage: "Failed to restore post" }), formatMessage))
      } finally {
        setRestoringId(null)
      }
    },
    [sessionId, onRestoreComplete, onOpenChange, formatMessage]
  )

  const handleDelete = React.useCallback(
    async (postId: string) => {
      setDeletingId(postId)
      setError(null)

      try {
        const updatedSession = await deleteArchivedSessionPost(sessionId, postId)
        onRestoreComplete?.(updatedSession)
      } catch (err) {
        setError(studioMutationError(err, formatMessage({ id: "post_studio.history.delete_failed", defaultMessage: "Failed to delete post" }), formatMessage))
      } finally {
        setDeletingId(null)
      }
    },
    [sessionId, onRestoreComplete, formatMessage]
  )

  return (
    <HistorySheetView
      open={open}
      onOpenChange={onOpenChange}
      archivedPosts={archivedPosts}
      peek={peek}
      modelNames={modelNames}
      onRestore={onRestoreComplete ? handleRestore : undefined}
      onDelete={onRestoreComplete ? handleDelete : undefined}
      restoringId={restoringId}
      deletingId={deletingId}
      error={error}
    />
  )
}
