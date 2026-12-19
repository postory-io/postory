"use client"

import { useState } from "react"
import { useIntl } from "react-intl"
import { format } from "date-fns"
import { AlertTriangle, Ban, Check, ExternalLink, Play, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { DateField, TimeField } from "@/components/ui/date-time-field"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { PostStatusBadge } from "@/components/post/PostStatusBadge"
import { Tooltip, TooltipContent, TooltipTrigger, Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import { deliveryPartCount, isApprovedFrozen } from "@/lib/approvedDelivery"
import { ApprovedDeliveryNotice } from "@/components/post/ApprovedDeliveryNotice"
import { ReconnectAccountButton } from "@/components/post/ReconnectAccountButton"
import { requiresReconnectForAutoPublish } from "@/components/post/scheduleAccountAvailability"
import { isScheduleWrite, scheduleToIso } from "@/components/post/composerScheduleDiff"
import { deliveryNoteMessage, scheduledFailureMessage } from "@/components/post/publishFailureMessage"
import { deliveryStageMessage, nextPartAtMessage } from "@/components/post/publishing/threadWait"
import type { ConnectorResponse } from "@/types/connector"
import type { ScheduledPost, ScheduledPostMode } from "@/types/scheduled-post"
import type { AccountSchedule } from "@/components/post/accountSchedule"
import { accountLabel, platformName } from "@/lib/platformNames"

interface ScheduleAccountRowProps {
  connector: ConnectorResponse
  isSelected: boolean
  isPublishNow: boolean
  isThread?: boolean
  primaryAccountId: string | null
  schedules: Record<string, AccountSchedule>
  existingRows?: Record<string, ScheduledPost>
  onToggleAccount: (id: string) => void
  /** A delivery already out (or going out): the channel stays part of the post. */
  locked?: boolean
  onUpdateSchedule: (id: string, field: "date" | "time", value: string) => void
  onPublishRow?: (id: string) => void
  onCancelRow?: (id: string) => void
  onDeleteRow?: (id: string) => void
  /** Reminder rows only: record that the user posted it themselves. */
  onMarkPublishedRow?: (id: string) => void
  /** Reminder rows only: record that the reminder was skipped. */
  onSkipRow?: (id: string) => void
  mode: ScheduledPostMode
  modeSelectionRequired?: boolean
  validationError?: string
}

export function ScheduleAccountRow({
  connector,
  isSelected,
  isPublishNow,
  schedules,
  existingRows,
  onToggleAccount,
  locked = false,
  onUpdateSchedule,
  onPublishRow,
  onCancelRow,
  onDeleteRow,
  onMarkPublishedRow,
  onSkipRow,
  mode,
  modeSelectionRequired = false,
  validationError,
}: ScheduleAccountRowProps) {
  const intl = useIntl()
  const [renderedAt] = useState(Date.now)
  const requiresReconnect = requiresReconnectForAutoPublish(connector)
  // The platform rides the avatar as a badge now; this label survives only for
  // the "View on <platform>" link, where the name has to be spelled out.
  const platformLabel =
    connector.platform === "threads"
      ? "Threads"
      : connector.platform === "x"
        ? "X/Twitter"
        : connector.platform
  // A reminder just nudges the user to post manually, so reconnect-required
  // credentials do not block selecting the account; only auto-publish needs
  // working platform authorization.
  const blockReconnect = requiresReconnect && mode !== "reminder"
  const existing = existingRows?.[connector.id]
  const status = existing?.status
  const isFailed = status === "failed"
  const isPublishedStatus = status === "published"
  const isCancelledStatus = status === "cancelled"
  const isPublishingStatus = status === "publishing"
  const isCancellationRequested = isPublishingStatus && !!existing?.cancelRequestedAt
  const isPending = status === "pending"
  const isSkipped = status === "skipped"
  const isReminded = status === "reminded"
  const isRetrying = isPublishingStatus && (existing?.retryCount ?? 0) > 0
  const isReminderRow = existing?.mode === "reminder"
  // An upload the network takes over several runs: what it waits on now.
  const stageMessage = !isPublishingStatus ? null
    : existing?.nextPart ? nextPartAtMessage(intl, existing.nextPart)
      : deliveryStageMessage(intl, existing?.deliveryStage, connector.platform)
  // Went out, with something its owner should do (YouTube refused the cover).
  const noteMessage = isPublishedStatus ? deliveryNoteMessage(existing?.deliveryNote, intl.formatMessage) : null
  const publishedParts = existing?.publishedPartCount ?? 0
  // The APPROVED part count on a frozen row — the draft's parts are not what
  // this delivery sends.
  const totalParts = Math.max(
    existing ? deliveryPartCount(existing) : 0,
    publishedParts,
  )
  // Frozen by an AI-app approval: this row sends the copy the user approved,
  // and the draft below stays editable without changing it.
  const isFrozenDelivery = !!existing && isApprovedFrozen(existing)

  const todayStr = format(new Date(), "yyyy-MM-dd")
  const sch = schedules[connector.id]
  const schIso = scheduleToIso(sch)
  const schDate = schIso ? new Date(schIso) : null
  // Instants, not strings: the backend sends "…:00Z" and this composer
  // re-serializes the same moment as "…:00.000Z", so a string compare called
  // every hydrated row a rewrite.
  const isWriteRow = isScheduleWrite(existing, schIso)
  // A published row can be scheduled AGAIN (a new delivery), so a past time it
  // is being given now is still an error — its own past time is not.
  const isPastSchedule =
    isSelected &&
    !isPublishingStatus &&
    schDate !== null &&
    isWriteRow &&
    schDate.getTime() <= renderedAt
  // A superseded row is the same history: a new time adds a delivery.
  const isRescheduleOfPublished = (isPublishedStatus || status === "superseded") && isWriteRow
  // A reminder's Post now does not "publish it sooner" — Postory posts it on
  // the user's behalf and spends a credit. Its tooltip says so.
  const publishLabel = isReminderRow
    ? intl.formatMessage({ id: "schedule_row.publish_for_me_now", defaultMessage: "Publish for me now" })
    : intl.formatMessage({ id: "schedule_row.publish_channel_now", defaultMessage: "Publish to this channel now" })
  const rowAction = "px-1.5 text-muted-foreground hover:text-foreground"
  const handle = connector.platform_username ? accountLabel(connector) : intl.formatMessage({ id: "schedule_row.account_fallback", defaultMessage: "channel" })

  // A row that already exists must stay uncheckable-off even on a broken
  // account: unchecking is how the user cancels or drops that delivery, and
  // freezing it made every other row unsaveable too. Only ARMING a new auto
  // delivery needs working credentials.
  const checkboxDisabled =
    locked ||
    (blockReconnect && !existing) ||
    isPublishNow ||
    isCancellationRequested ||
    modeSelectionRequired
  const disabledReason = locked
    ? isPublishedStatus && existing?.platformDeleted
      ? intl.formatMessage(
        { id: "composer.channels.locked_deleted", defaultMessage: "Deleted from {platform} — it stays part of this post." },
        { platform: platformName(connector.platform, "account") },
      )
      : isPublishedStatus && existing?.tiktokInbox
      ? intl.formatMessage({ id: "composer.channels.locked_tiktok_inbox", defaultMessage: "Sent to your TikTok inbox — it stays part of this post." })
      : intl.formatMessage({ id: "composer.channels.locked", defaultMessage: "Already published there — it stays part of this post." })
    : modeSelectionRequired
    ? intl.formatMessage({ id: "schedule_row.disabled.mode_required", defaultMessage: "Choose Auto-publish or Remind to post before adding another channel." })
    : isCancellationRequested
      ? intl.formatMessage({ id: "schedule_row.disabled.cancel_requested", defaultMessage: "Cancellation has already been requested while publishing finishes." })
      : isPublishNow
        ? intl.formatMessage({ id: "schedule_row.disabled.publish_now", defaultMessage: "This channel is selected under Publish now. Uncheck it there to schedule it instead." })
        : blockReconnect
          ? isSelected
            ? intl.formatMessage({ id: "schedule_row.disabled.reconnect_to_change", defaultMessage: "Reconnect this channel before saving changes to its automatic schedule." })
            : intl.formatMessage({ id: "schedule_row.disabled.reconnect_to_auto", defaultMessage: "Reconnect this channel to auto-publish, or use Remind to post." })
          : null
  const disabledReasonId = `schedule-disabled-${connector.id}`
  const pastErrorId = `schedule-past-${connector.id}`
  const validationErrorId = `schedule-validation-${connector.id}`
  // The date and time are invalid only for a past time; a content or media
  // error (validationError) is the row's own message, never these fields'.
  const fieldDescribedBy = isPastSchedule ? pastErrorId : undefined

  return (
    <div
      data-schedule-row={connector.id}
      className={cn(
        "overflow-hidden rounded-lg border border-border bg-card",
        (blockReconnect || isPublishNow) && "opacity-60",
        validationError && "border-destructive/50",
      )}
    >
      <div
        className={cn(
          "flex items-center gap-3 p-3 transition-colors",
          (blockReconnect || isPublishNow) && "bg-muted/30",
        )}
      >
        <Tooltip>
          <TooltipTrigger asChild>
            <span
              tabIndex={checkboxDisabled ? 0 : undefined}
              aria-label={checkboxDisabled
                ? intl.formatMessage({ id: "schedule_row.cannot_schedule", defaultMessage: "Cannot schedule {handle}" }, { handle })
                : undefined}
              aria-describedby={checkboxDisabled ? disabledReasonId : undefined}
              className={
                isPublishNow || blockReconnect || isCancellationRequested || modeSelectionRequired
                  ? "inline-flex"
                  : "contents"
              }
            >
              <Checkbox
                checked={isSelected && !isPublishNow}
                disabled={checkboxDisabled}
                aria-label={intl.formatMessage({ id: "schedule_row.schedule_account", defaultMessage: "Schedule {handle}" }, { handle })}
                aria-describedby={checkboxDisabled ? disabledReasonId : undefined}
                onCheckedChange={() => {
                  if (!checkboxDisabled) onToggleAccount(connector.id)
                }}
              />
            </span>
          </TooltipTrigger>
          {disabledReason && (
            <TooltipContent>
              {disabledReason}
            </TooltipContent>
          )}
        </Tooltip>
        {disabledReason && (
          <span id={disabledReasonId} className="sr-only">{disabledReason}</span>
        )}
        <PlatformAvatar
          platform={connector.platform}
          avatarUrl={connector.platform_avatar_url}
          username={connector.platform_username}
          displayName={connector.platform_display_name}
          size={28}
        />
        <div className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-sm font-medium">
            {accountLabel(connector)}
          </span>
          {status && (
            <span className="flex items-center gap-1 text-xs text-muted-foreground">
              <PostStatusBadge
                status={status}
                mode={existing?.mode}
                failureCode={existing?.failureCode}
                tiktokInbox={isPublishedStatus && !!existing?.tiktokInbox}
                size="sm"
                className="shrink-0"
              />
              {isPublishedStatus && existing?.publishedAt && (
                <span className="truncate">
                  · {intl.formatDate(new Date(existing.publishedAt), { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}
                </span>
              )}
              {stageMessage && (
                <Hint content={stageMessage} clipped>
                  <span data-testid="schedule-row-stage" className="truncate">· {stageMessage}</span>
                </Hint>
              )}
              {isFailed && publishedParts > 0 && (() => {
                const partsPosted = intl.formatMessage(
                  { id: "schedule_row.parts_posted", defaultMessage: "{posted} of {total} parts posted" },
                  { posted: publishedParts, total: totalParts },
                )
                return (
                  <Hint content={partsPosted} clipped>
                    <span className="truncate">· {partsPosted}</span>
                  </Hint>
                )
              })()}
            </span>
          )}
        </div>
        {requiresReconnect && <ReconnectAccountButton connector={connector} />}
        {isPublishNow && (
          <span className="shrink-0 text-[10px] font-medium text-muted-foreground">
            {intl.formatMessage({ id: "schedule_row.publish_now", defaultMessage: "Publish now" })}
          </span>
        )}
        {existing && (
          // Labelled, never bare icons (▷ and ⊘ read as nothing);
          // the tooltip says the longer sense. The handle truncates, never these.
          <div className="flex shrink-0 items-center gap-0.5">
            {/* An unticked row is dropped by the next save:
                no Post now on a delivery that save deletes. */}
            {(isPending || isReminded || isFailed) && isSelected && onPublishRow && (
              <Tooltip>
                <TooltipTrigger asChild>
                  {/* Radix swallows pointer events on a disabled button, so the
                      reason has to hang off a wrapper to stay reachable. */}
                  <span className="inline-flex">
                    <Button
                      variant="ghost"
                      size="xs"
                      data-testid="schedule-row-publish"
                      disabled={requiresReconnect}
                      onClick={() => onPublishRow(existing.id)}
                      className={rowAction}
                    >
                      <Play />
                      {intl.formatMessage({ id: "schedule_row.post_now", defaultMessage: "Publish now" })}
                    </Button>
                  </span>
                </TooltipTrigger>
                <TooltipContent>
                  {requiresReconnect
                    ? intl.formatMessage({ id: "schedule_row.reconnect_before_publishing", defaultMessage: "Reconnect this channel before publishing." })
                    : publishLabel}
                </TooltipContent>
              </Tooltip>
            )}
            {isReminderRow && (isPending || isReminded) && onMarkPublishedRow && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="xs"
                    data-testid="schedule-row-mark-published"
                    onClick={() => onMarkPublishedRow(existing.id)}
                    className={rowAction}
                  >
                    <Check />
                    {intl.formatMessage({ id: "schedule_row.mark_posted", defaultMessage: "Mark posted" })}
                  </Button>
                </TooltipTrigger>
                <TooltipContent>{intl.formatMessage({ id: "schedule_row.posted_myself", defaultMessage: "I posted this myself" })}</TooltipContent>
              </Tooltip>
            )}
            {isReminderRow && (isPending || isReminded) && onSkipRow && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="xs"
                    data-testid="schedule-row-skip"
                    onClick={() => onSkipRow(existing.id)}
                    className={rowAction}
                  >
                    <Ban />
                    {intl.formatMessage({ id: "schedule_row.skip", defaultMessage: "Skip" })}
                  </Button>
                </TooltipTrigger>
                <TooltipContent>{intl.formatMessage({ id: "schedule_row.skip_reminder", defaultMessage: "Skip reminder" })}</TooltipContent>
              </Tooltip>
            )}
            {((isPublishingStatus && !isCancellationRequested) ||
              (!isReminderRow && (isPending || isReminded))) &&
              onCancelRow && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="xs"
                    data-testid="schedule-row-cancel"
                    onClick={() => onCancelRow(existing.id)}
                    className={rowAction}
                  >
                    <Ban />
                    {intl.formatMessage({ id: "schedule_row.cancel", defaultMessage: "Cancel" })}
                  </Button>
                </TooltipTrigger>
                <TooltipContent>{intl.formatMessage({ id: "schedule_row.cancel_delivery", defaultMessage: "Cancel this channel's delivery" })}</TooltipContent>
              </Tooltip>
            )}
            {(isCancelledStatus || isFailed || isSkipped) && onDeleteRow && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="xs"
                    data-testid="schedule-row-remove"
                    onClick={() => onDeleteRow(existing.id)}
                    className={cn(rowAction, "hover:text-block-text")}
                  >
                    <Trash2 />
                    {intl.formatMessage({ id: "schedule_row.remove", defaultMessage: "Remove" })}
                  </Button>
                </TooltipTrigger>
                <TooltipContent>{intl.formatMessage({ id: "schedule_row.remove_delivery", defaultMessage: "Remove this delivery" })}</TooltipContent>
              </Tooltip>
            )}
          </div>
        )}
      </div>

      {isSelected && (
        <div className="space-y-1 border-t border-border px-3 py-2.5">
          {isFrozenDelivery && existing && (
            <ApprovedDeliveryNotice row={existing} showCopy className="pb-1" />
          )}

          <div className="flex items-center gap-2">
            <DateField
              aria-label={intl.formatMessage({ id: "schedule_row.date_for", defaultMessage: "Schedule date for {handle}" }, { handle })}
              aria-invalid={isPastSchedule || undefined}
              aria-describedby={fieldDescribedBy}
              value={sch?.date ?? ""}
              onValueChange={(date) => onUpdateSchedule(connector.id, "date", date)}
              min={format(new Date(), "yyyy-MM-dd")}
              disabled={isPublishingStatus || blockReconnect}
              className="flex-1"
            />
            <TimeField
              aria-label={intl.formatMessage({ id: "schedule_row.time_for", defaultMessage: "Schedule time for {handle}" }, { handle })}
              aria-invalid={isPastSchedule || undefined}
              aria-describedby={fieldDescribedBy}
              value={sch?.time ?? ""}
              onValueChange={(clock) => onUpdateSchedule(connector.id, "time", clock)}
              min={sch?.date === todayStr ? format(new Date(), "HH:mm") : undefined}
              disabled={isPublishingStatus || blockReconnect}
              className="min-w-0 flex-1"
            />
          </div>

          {isPastSchedule && (
            <p id={pastErrorId} role="alert" className="flex items-center gap-1.5 text-xs text-block-text">
              <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
              {intl.formatMessage({ id: "schedule_row.pick_future", defaultMessage: "Pick a time in the future to schedule this post." })}
            </p>
          )}

          {isRescheduleOfPublished && !isPastSchedule && (
            <p className="text-[11px] text-muted-foreground">
              {intl.formatMessage({ id: "schedule_row.schedule_again", defaultMessage: "Schedule again — this adds a new delivery. The one already posted stays." })}
            </p>
          )}

          {blockReconnect && !!existing && (
            <p className="text-[11px] text-muted-foreground">
              {intl.formatMessage({ id: "schedule_row.reconnect_to_change_delivery", defaultMessage: "Reconnect to change this delivery. Unchecking it drops it on save." })}
            </p>
          )}

          {validationError && (
            <p id={validationErrorId} role="alert" className="flex items-start gap-1.5 text-xs text-block-text">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
              {validationError}
            </p>
          )}

          {noteMessage && (
            <p data-testid="schedule-row-note" className="flex items-start gap-1.5 text-xs text-wait-text">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
              {noteMessage}
            </p>
          )}

          {isPublishedStatus && existing?.platformPostUrl && (
            <a
              href={existing.platformPostUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-xs text-primary underline underline-offset-2 hover:text-primary/80"
            >
              <ExternalLink className="size-3" aria-hidden="true" />
              {intl.formatMessage({ id: "schedule_row.view_on", defaultMessage: "View on {platform}" }, { platform: platformLabel })}
            </a>
          )}

          {isFailed && (
            <div role="alert" className="flex items-start gap-2 rounded-md border border-block/40 bg-block/10 p-2">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-block-text" aria-hidden="true" />
              <p className="text-xs text-block-text">
                {scheduledFailureMessage(existing?.failureCode, existing?.mediaReason, intl.formatMessage)}
              </p>
            </div>
          )}

          {isRetrying && existing && (
            <div role="status" className="flex items-start gap-2 rounded-md border border-wait/40 bg-wait/10 p-2">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-wait-text" aria-hidden="true" />
              <div className="text-xs text-wait-text">
                <p>
                  {intl.formatMessage(
                    { id: "schedule_row.attempt_failed", defaultMessage: "Attempt {attempt} failed" },
                    { attempt: existing.retryCount },
                  )}
                </p>
                {existing.nextRetryAt && (
                  <p className="mt-0.5 text-wait-text">
                    {intl.formatMessage(
                      { id: "schedule_row.next_retry", defaultMessage: "Next retry: {time}" },
                      { time: intl.formatTime(new Date(existing.nextRetryAt), { hour: "numeric", minute: "2-digit" }) },
                    )}
                  </p>
                )}
              </div>
            </div>
          )}

          {isCancellationRequested && (
            <div role="status" className="flex items-start gap-2 rounded-md border border-wait/40 bg-wait/10 p-2">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-wait-text" aria-hidden="true" />
              <p className="text-xs text-wait-text">
                {intl.formatMessage({ id: "schedule_row.cancellation_requested", defaultMessage: "Cancellation requested. Publishing was already in progress, so this post may still go live." })}
              </p>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
