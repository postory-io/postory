"use client"

import { useState, type ReactNode } from "react"
import { useRouter } from "next/navigation"
import { BarChart3, Check, CircleStop, Loader2, MessageSquarePlus, MoreHorizontal, Pencil, Trash2 } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Hint } from "@/components/ui/tooltip"
import { AddCommentDialog } from "@/components/post/AddCommentDialog"
import { DeleteFromPlatformDialog } from "@/components/post/DeleteFromPlatformDialog"
import { EditOnPlatformDialog } from "@/components/post/EditOnPlatformDialog"
import { StopWaitingDialog, stopWaitingLabel } from "@/components/post/StopWaitingDialog"
import { PostStatsPanel } from "@/components/calendar/cards/PostStatsPanel"
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext"
import { platformLabel } from "@/components/post/scheduleRowInsight"
import type { PostCardMenuAction } from "@/components/post/postCardActions"
import { atHandle, platformHasStats } from "@/lib/platformNames"
import { useNetworks } from "@/contexts/NetworksContext"
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext"
import { apiErrorText } from "@/lib/apiErrorText"
import { postsListPostUrl } from "@/lib/postsListUrl"
import { cn } from "@/lib/utils"
import { duplicatePost } from "@/services/posts"
import {
  getPlatformDeletions, getWaitingDeliveries, isEditable, offersComment, type PlatformDelivery, type WaitingDelivery,
} from "@/services/platformDeletions"

const NEVER_BLOCK = () => false

/** A live delivery the dialog can delete, now or once its account is reconnected. */
const offersDelete = (d: PlatformDelivery) =>
  (d.status === "published" || d.status === "partly_deleted") &&
  (d.capability === "available" || d.capability === "needs_reconnect")

type Stats = { deliveryId: string; connectionId: string | null }

/** One row of a card's "⋯". */
export interface PostCardMenuItem {
  icon: ReactNode
  label: string
  onClick: () => void
  /** Red: a move that removes. */
  danger?: boolean
  /** A setting it turns on and off (Ghost post): ticked while on. */
  checked?: boolean
  /** Why it is off: the row stays, greyed, and says so. */
  disabledReason?: string | null
  /** What it does, on hover. */
  hint?: string
  /** Its icon as a top button, where it differs from its row's (the list's Archive is a trash can there). */
  topIcon?: ReactNode
}

/** The trigger: 32px, 44px on a touch screen. */
export const POST_CARD_MENU_TRIGGER = "size-8 pointer-coarse:size-11"

/**
 * A post card's top icon buttons: Open in editor and the move that
 * removes the post (`postCardActions().top`), each its name on hover, the size of
 * the card's "⋯" beside them.
 */
export function PostCardTopActions({
  order,
  items,
  disabled = false,
  disabledReason,
}: {
  order: readonly PostCardMenuAction[]
  items: Partial<Record<PostCardMenuAction, PostCardMenuItem>>
  disabled?: boolean
  disabledReason?: string | null
}) {
  return (
    <>
      {order.map((key) => {
        const item = items[key]
        if (!item) return null
        const off = disabled || !!item.disabledReason
        return (
          <Hint key={key} content={(disabled ? disabledReason : item.disabledReason) ?? item.label}>
            <button
              type="button"
              aria-label={item.label}
              data-testid={`post-card-top-${key}`}
              // The card header sizes its other buttons; these keep the "⋯"'s target.
              data-card-menu=""
              disabled={off}
              onClick={(e) => {
                e.stopPropagation()
                item.onClick()
              }}
              className={cn(
                "inline-flex shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4",
                POST_CARD_MENU_TRIGGER,
                item.danger && "hover:text-block-text",
              )}
            >
              {item.topIcon ?? item.icon}
            </button>
          </Hint>
        )
      })}
    </>
  )
}

/** Tell the list (and the calendar) a post changed: they refetch. */
function announceChange(postId: string) {
  window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId } }))
}

/** Duplicate: a new draft of the post, opened on Drafts. */
export function useDuplicatePost(postId: string) {
  const intl = useIntl()
  const router = useRouter()
  const blockDraft = useOptionalCalendarGate()?.blockDraft ?? NEVER_BLOCK
  const [busy, setBusy] = useState(false)
  const duplicate = async () => {
    if (busy || blockDraft()) return
    setBusy(true)
    try {
      const draft = await duplicatePost(postId)
      toast.success(intl.formatMessage({ id: "calendar.post_actions.duplicated", defaultMessage: "Duplicated to a new draft" }))
      announceChange(postId)
      router.push(postsListPostUrl(draft.id, "drafts"))
    } catch (err) {
      toast.error(intl.formatMessage({ id: "calendar.post_actions.duplicate_failed", defaultMessage: "Couldn't duplicate post" }), {
        description: apiErrorText(err, intl),
      })
    } finally {
      setBusy(false)
    }
  }
  return { duplicate, busy }
}

/**
 * A post card's one "⋯", the same on the chat card, the
 * posts list's card and its Compact row: the rows `postCardActions` names, in
 * its order, each where it applies — `main` (Open in editor, Duplicate, Ghost
 * post), then for a post that went out its own rows (each scheduled delivery's
 * Stats, Edit on the platforms that take a live edit, one Add a comment for
 * the accounts that take one, Delete from the platforms it can be deleted from — read when the menu opens, so the card
 * needs no rows), for one going out now a stop for each delivery
 * that still waits (`StopWaitingDialog`), then past a line `end` (Move to Drafts, Archive or Delete,
 * Delete permanently).
 */
export function PostCardMoreMenu({
  order,
  items,
  publishedPostId,
  stop,
  onChanged,
  disabled = false,
  disabledReason,
}: {
  order: { main: readonly PostCardMenuAction[]; end: readonly PostCardMenuAction[] }
  /** The surface's row for each action it offers; one it has none for is left out. */
  items: Partial<Record<PostCardMenuAction, PostCardMenuItem>>
  /** The post whose deliveries the published rows read (`order.main` has "published"). */
  publishedPostId?: string | null
  /** The post whose waiting deliveries can be stopped (`order.main` has "stop"), and the one account shown, when one is. */
  stop?: { postId: string; accountId?: string | null } | null
  /** After a published row changed the live post (an edit, a comment, a delete), beside the list's own event. */
  onChanged?: () => void
  disabled?: boolean
  disabledReason?: string | null
}) {
  const intl = useIntl()
  // Stats read the catalog's capabilities: re-render once it lands.
  useNetworks()
  const [open, setOpen] = useState(false)
  const [deliveries, setDeliveries] = useState<PlatformDelivery[] | null>(null)
  const [stats, setStats] = useState<Stats | null>(null)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [editing, setEditing] = useState<PlatformDelivery | null>(null)
  const [commenting, setCommenting] = useState<PlatformDelivery[] | null>(null)
  const [waiting, setWaiting] = useState<WaitingDelivery[] | null>(null)
  const [stopping, setStopping] = useState<WaitingDelivery | null>(null)
  // The app shell carries the gate; a card mounted alone has nothing to lock.
  const blockWrite = useOptionalCalendarGate()?.blockWrite ?? NEVER_BLOCK
  const readsPublished = order.main.includes("published") && !!publishedPostId
  const stopPostId = order.main.includes("stop") ? stop?.postId : undefined

  const changed = () => {
    const changedId = publishedPostId ?? stop?.postId
    if (changedId) announceChange(changedId)
    onChanged?.()
  }

  const onOpenChange = (next: boolean) => {
    setOpen(next)
    if (!next) {
      setStats(null)
      return
    }
    if (stopPostId) {
      getWaitingDeliveries(stopPostId).then(setWaiting, (err) => {
        setWaiting([])
        console.error("Loading a post's waiting deliveries failed", err)
      })
    }
    if (!readsPublished) return
    getPlatformDeletions(publishedPostId).then(setDeliveries, (err) => {
      setDeliveries([])
      console.error("Loading a post's deliveries failed", err)
    })
  }

  // Stats read a scheduled delivery's numbers (a "Publish now" one has none there).
  const statsRows = (deliveries ?? []).filter(
    (d) => d.delivery_kind === "scheduled" && d.status === "published" && platformHasStats(d.platform),
  )
  // Edit on: each live delivery whose account may edit it there.
  const editRows = (deliveries ?? []).filter(isEditable)
  // Delete from: only the platforms a delivery can be deleted from.
  const platforms = [...new Set((deliveries ?? []).filter(offersDelete).map((d) => d.platform))]
    .map(platformLabel)
    .join(", ")
  const label = intl.formatMessage({ id: "posts.card.more_actions", defaultMessage: "More actions" })
  const statsLabel = intl.formatMessage({ id: "calendar.post_stats.title", defaultMessage: "Stats" })

  const row = (
    key: string,
    icon: ReactNode,
    text: string,
    onClick: () => void,
    opts?: { danger?: boolean; testId?: string; checked?: boolean; disabledReason?: string | null; hint?: string },
  ) => {
    const button = (
      <button
        key={key}
        type="button"
        role={opts?.checked === undefined ? "menuitem" : "menuitemcheckbox"}
        disabled={!!opts?.disabledReason}
        aria-checked={opts?.checked === undefined ? undefined : opts.checked}
        data-testid={opts?.testId ?? `post-card-menu-${key}`}
        onClick={onClick}
        className={cn(
          "flex min-h-8 w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm text-foreground hover:bg-muted disabled:opacity-50 pointer-coarse:min-h-11",
          opts?.danger && "text-block-text",
        )}
      >
        {icon}
        <span className="min-w-0 flex-1 truncate">{text}</span>
        {opts?.checked && <Check className="size-3.5 shrink-0 text-spot-text" aria-hidden />}
      </button>
    )
    const said = opts?.disabledReason ?? opts?.hint
    return said ? <Hint key={key} content={said} side="left">{button}</Hint> : button
  }

  const itemRow = (key: PostCardMenuAction) => {
    const item = items[key]
    if (!item) return null
    return row(key, item.icon, item.label, () => {
      // A setting stays open to show its tick; a move closes the menu.
      if (item.checked === undefined) setOpen(false)
      item.onClick()
    }, { danger: item.danger, checked: item.checked, disabledReason: item.disabledReason, hint: item.hint })
  }

  const mainRows = order.main.flatMap((key) => (key === "published" || key === "stop" ? [] : [itemRow(key)])).filter(Boolean)
  const endRows = order.end.map(itemRow).filter(Boolean)
  const publishedRows = readsPublished ? (
    deliveries === null ? (
      <div key="loading" className="flex justify-center py-1.5"><Loader2 className="size-3.5 animate-spin text-muted-foreground" /></div>
    ) : (
      <>
        {statsRows.map((d) =>
          row(
            `stats-${d.delivery_id}`,
            <BarChart3 className="size-3.5" />,
            statsRows.length > 1 && d.username ? `${statsLabel} · ${atHandle(d.username, d.platform)}` : statsLabel,
            () => setStats({ deliveryId: d.delivery_id, connectionId: d.connection_id }),
            { testId: "published-menu-stats" },
          ),
        )}
        {editRows.map((d) => {
          const editLabel = intl.formatMessage(
            { id: "calendar.post_actions.edit_on_platform", defaultMessage: "Edit on {platform}" },
            { platform: platformLabel(d.platform) },
          )
          return row(
            `edit-${d.delivery_id}`,
            <Pencil className="size-3.5" />,
            editRows.length > 1 && d.username ? `${editLabel} · ${d.username}` : editLabel,
            () => {
              setOpen(false)
              setEditing(d)
            },
            { testId: "published-menu-edit-platform" },
          )
        })}
        {(deliveries ?? []).some(offersComment) &&
          row(
            "add-comment",
            <MessageSquarePlus className="size-3.5" />,
            intl.formatMessage({ id: "calendar.post_actions.add_comment", defaultMessage: "Add a comment…" }),
            () => {
              setOpen(false)
              if (!blockWrite()) setCommenting(deliveries)
            },
            { testId: "published-menu-add-comment" },
          )}
        {platforms &&
          row(
            "delete-platform",
            <Trash2 className="size-3.5" />,
            intl.formatMessage(
              { id: "calendar.post_actions.delete_from_platform", defaultMessage: "Delete from {platform}" },
              { platform: platforms },
            ),
            () => {
              setOpen(false)
              setDeleteOpen(true)
            },
            { danger: true, testId: "published-menu-delete-platform" },
          )}
      </>
    )
  ) : null
  const stopRows = (waiting ?? []).filter((d) => !stop?.accountId || d.connection_id === stop.accountId)
  const waitingRows = !stopPostId ? null
    : waiting === null && !readsPublished ? (
      <div key="loading-waiting" className="flex justify-center py-1.5"><Loader2 className="size-3.5 animate-spin text-muted-foreground" /></div>
    ) : stopRows.map((d) =>
      row(
        `stop-${d.delivery_id}`,
        <CircleStop className="size-3.5" />,
        stopWaitingLabel(intl, d, stopRows.length > 1),
        () => {
          setOpen(false)
          setStopping(d)
        },
        { testId: "post-card-menu-stop" },
      ),
    )
  if (mainRows.length === 0 && endRows.length === 0 && !readsPublished && !stopPostId) return null

  const trigger = (
    <button
      type="button"
      aria-label={label}
      data-testid="post-card-menu"
      data-card-menu=""
      disabled={disabled}
      onClick={(e) => e.stopPropagation()}
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-50",
        POST_CARD_MENU_TRIGGER,
      )}
    >
      <MoreHorizontal className="size-4" />
    </button>
  )

  return (
    <>
      <Popover open={open} onOpenChange={onOpenChange}>
        <Hint content={disabled ? disabledReason : label}>
          <PopoverTrigger asChild>{trigger}</PopoverTrigger>
        </Hint>
        <PopoverContent
          align="end"
          role="menu"
          className={cn("p-1.5", stats ? "w-80 max-w-[calc(100vw-1rem)] p-3" : "w-56")}
          data-testid="post-card-menu-content"
          onClick={(e) => e.stopPropagation()}
        >
          {stats ? (
            <PostStatsPanel scheduledPostId={stats.deliveryId} connectionId={stats.connectionId} onBack={() => setStats(null)} />
          ) : (
            <div className="flex flex-col">
              {mainRows}
              {publishedRows}
              {waitingRows}
              {endRows.length > 0 && (mainRows.length > 0 || readsPublished) && (
                <div role="separator" className="-mx-1.5 my-1 h-px bg-border" />
              )}
              {endRows}
            </div>
          )}
        </PopoverContent>
      </Popover>
      {stop && (
        <StopWaitingDialog
          postId={stop.postId}
          delivery={stopping}
          onOpenChange={(next) => { if (!next) setStopping(null) }}
          onStopped={changed}
        />
      )}
      {publishedPostId && (
        <>
          <EditOnPlatformDialog
            postId={publishedPostId}
            delivery={editing}
            onOpenChange={(next) => { if (!next) setEditing(null) }}
            onEdited={changed}
          />
          <AddCommentDialog
            postId={publishedPostId}
            deliveries={commenting}
            onOpenChange={(next) => { if (!next) setCommenting(null) }}
            onAdded={changed}
          />
          <DeleteFromPlatformDialog
            postId={publishedPostId}
            open={deleteOpen}
            onOpenChange={setDeleteOpen}
            onDeleted={changed}
          />
        </>
      )}
    </>
  )
}
