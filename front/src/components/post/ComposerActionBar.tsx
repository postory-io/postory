"use client"

import { Fragment, type ReactNode } from "react"
import { useAccessState } from "@/hooks/useAccessState"
import { useIntl } from "react-intl"
import { AlertTriangle, CalendarX2, ChevronDown, Loader2, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import type { ComposerIssue } from "@/components/post/composerIssues"
import { IssuesBadge } from "@/components/post/IssuesBadge"
import type { SplitAction } from "@/components/post/useComposerSplitActions"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

/** The menu's ways out that leave for a network; the rest save or stop. */
const SENDS: ReadonlySet<SplitAction["key"]> = new Set(["schedule", "publish", "queue"])

interface ComposerActionBarProps {
  isBusy: boolean
  /** At the left: the post's Tags and Repeat. */
  left?: ReactNode
  /** A line over the buttons: what sending agrees to (TikTok's declaration). */
  notice?: ReactNode
  /** Creating a Set: the primary alone — no date, draft, issues or menu, and no plan asked (nothing is sent). */
  primaryOnly?: boolean
  /** Before Save draft: the date chip. */
  when?: ReactNode
  saveDraftLabel: string
  onSaveDraft: () => void
  saveDraftDisabled: boolean
  /** Why Save draft is off, said on it. */
  saveDraftReason?: string | null
  primaryLabel: string
  primaryDisabled: boolean
  /** Why the primary is off, said on it. */
  primaryReason?: string | null
  onPrimary: () => void
  /** The split menu: Publish now…, Add to queue, Save draft, Cancel schedule, Move to archive. */
  menuActions: SplitAction[]
  /** Every current reason the post can't go out; each click sends the user to it. */
  issues: ComposerIssue[]
  onIssue: (key: string) => void
  /** An issue's Reconnect: its key (`reconnect:<account id>`). */
  onReconnect: (key: string) => void
  /** An issue's one-click fix (`action: "move_link"`): its key. */
  onMoveLink?: (key: string) => void
  deliveryMediaStatus?: "uploading" | "error"
}

/**
 * The composer's footer, always in view. Left: Tags, Repeat — no Cancel: it
 * read as cancelling the post's schedule while it only closed;
 * the header's X, Escape and a click outside close, through the unsaved-edits
 * guard. Right:
 * the date chip, Save draft, one issues badge listing everything that stops
 * the post, and the split primary — its label stable ("Schedule", "Set
 * reminder", "Update"), its other ways out in the menu.
 */
export function ComposerActionBar({
  isBusy, left, notice, primaryOnly = false, when, saveDraftLabel, onSaveDraft, saveDraftDisabled, saveDraftReason, primaryLabel,
  primaryDisabled, primaryReason, onPrimary, menuActions, issues, onIssue, onReconnect, onMoveLink,
  deliveryMediaStatus,
}: ComposerActionBarProps) {
  // View mode keeps the whole composer — drafts still save — but a send asks for a plan.
  const { isReadOnly, planFirst } = useAccessState()
  const intl = useIntl()
  const reason = primaryDisabled && (primaryOnly || !isReadOnly) ? primaryReason ?? undefined : undefined
  const draftReason = saveDraftDisabled && !isBusy ? saveDraftReason ?? undefined : undefined
  const sendKeys = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘↵" : "Ctrl+↵"

  return (
    <div
      data-testid="composer-footer"
      className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-t border-line2 bg-panel px-4 pt-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))] short:pt-1.5 short:pb-[calc(0.375rem+env(safe-area-inset-bottom))] shrink-0"
    >
      {notice && <div className="basis-full md:text-end">{notice}</div>}
      <div className="flex min-w-0 flex-wrap items-center gap-1">
        {left}
      </div>
      <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-2 max-sm:basis-full md:flex-none md:flex-nowrap">
        {deliveryMediaStatus && (
          <span
            data-testid="composer-media-status"
            data-status={deliveryMediaStatus}
            role={deliveryMediaStatus === "error" ? "alert" : "status"}
            className={deliveryMediaStatus === "error"
              ? "flex items-center gap-1 text-xs text-block-text"
              : "flex items-center gap-1 text-xs text-muted-foreground"}
          >
            {deliveryMediaStatus === "error"
              ? <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
              : <Loader2 className="size-3.5 shrink-0 animate-spin" aria-hidden="true" />}
            <span className="whitespace-nowrap">
              {deliveryMediaStatus === "error"
                ? intl.formatMessage({ id: "composer.footer.fix_failed_media", defaultMessage: "Fix failed media" })
                : intl.formatMessage({ id: "composer.footer.uploading_media", defaultMessage: "Uploading media…" })}
            </span>
          </span>
        )}

        {!primaryOnly && when}

        {/* A disabled button gets no pointer events: Hint wraps it in a span
            that carries the reason, as the split's does. */}
        {!primaryOnly && <span className="hidden sm:inline-flex">
          <Hint content={draftReason}>
            <Button
              variant="outline"
              onClick={onSaveDraft}
              disabled={isBusy || saveDraftDisabled}
              aria-describedby={draftReason ? "composer-save-draft-reason" : undefined}
              data-testid="composer-save-draft"
            >
              {saveDraftLabel}
            </Button>
          </Hint>
          {draftReason && <span id="composer-save-draft-reason" className="sr-only">{draftReason}</span>}
        </span>}

        {!primaryOnly && issues.length > 0 && <IssuesBadge issues={issues} onIssue={onIssue} onReconnect={onReconnect} onMoveLink={onMoveLink} />}

        <div className="flex flex-1 sm:flex-none" data-testid="composer-split">
          <Hint
            content={reason ?? intl.formatMessage({ id: "composer.footer.send_shortcut", defaultMessage: "{label} ({keys})" }, { label: primaryLabel, keys: sendKeys })}
            wrapperClassName="flex-1 sm:flex-none"
          >
            <Button
              data-testid="composer-primary"
              variant="accent"
              onClick={() => { if (primaryOnly || !planFirst()) onPrimary() }}
              disabled={(primaryDisabled && (primaryOnly || !isReadOnly)) || isBusy}
              aria-busy={isBusy || undefined}
              aria-describedby={reason ? "composer-primary-reason" : undefined}
              className={cn("flex-1 sm:flex-none", !primaryOnly && "rounded-r-none")}
            >
              {isBusy ? <Loader2 className="size-4 animate-spin mr-1.5" aria-hidden="true" /> : null}
              {primaryLabel}
            </Button>
          </Hint>
          {reason && <span id="composer-primary-reason" className="sr-only">{reason}</span>}
          {!primaryOnly && <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                data-testid="composer-split-menu"
                variant="accent"
                size="icon"
                disabled={isBusy}
                aria-label={intl.formatMessage({ id: "composer.split.more", defaultMessage: "More ways to send" })}
                className="rounded-l-none border-l border-accent-foreground/20"
              >
                <ChevronDown className="size-4" aria-hidden="true" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-48">
              {menuActions.map((action) => (
                <Fragment key={action.key}>
                  {/* Cancel schedule and Move to archive send nothing: set apart, and open in view mode. */}
                  {(action.key === "cancel" || (action.key === "archive" && !menuActions.some((a) => a.key === "cancel"))) && <DropdownMenuSeparator />}
                  <DropdownMenuItem
                    data-testid={`composer-split-${action.key}`}
                    disabled={action.disabled && !(isReadOnly && SENDS.has(action.key))}
                    onSelect={() => { if (!SENDS.has(action.key) || !planFirst()) action.onSelect() }}
                    className={action.key === "archive" ? "text-block-text focus:text-block-text" : undefined}
                  >
                    {action.key === "cancel" && <CalendarX2 className="size-4" aria-hidden="true" />}
                    {action.key === "archive" && <Trash2 className="size-4" aria-hidden="true" />}
                    {action.label}
                  </DropdownMenuItem>
                </Fragment>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>}
        </div>
      </div>
    </div>
  )
}
