"use client"

import { AlertTriangle, Ban, CalendarClock, CalendarDays, CalendarX2, ChevronDown } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Switch } from "@/components/ui/switch"
import { DateField, TimeField } from "@/components/ui/date-time-field"
import { ScheduleAccountRow } from "@/components/post/ScheduleAccountRow"
import { formatSlotTime } from "@/components/post/composerPaceWarnings"
import { browserTimeZoneLabel, formatClockAt } from "@/components/calendar/timeFormat"
import { isoToSchedule } from "@/components/post/composerScheduleSeed"
import { useNextFreeSlot } from "@/components/calendar/queueSlots"
import { cn } from "@/lib/utils"
import type { AccountSchedule } from "@/components/post/accountSchedule"
import type { ComposerView } from "@/components/post/composerContext"
import { accountLabel } from "@/lib/platformNames"
import { queueOffered } from "@/lib/postingSlots"

/** "Fri, Nov 20, 9:30 AM" (de "Fr., 20. Nov., 09:30"): the chip's time, in the
 *  user's language and its clock — the calendar's own (`formatClockAt`). */
export function formatChipTime(schedule: AccountSchedule, intl: Pick<IntlShape, "formatDate" | "locale">): string {
  const date = new Date(`${schedule.date}T${schedule.time}:00`)
  if (Number.isNaN(date.getTime())) return `${schedule.date} ${schedule.time}`
  return `${intl.formatDate(date, { weekday: "short", day: "numeric", month: "short" })}, ${formatClockAt(date, intl.locale)}`
}

/**
 * The footer's date chip: one time for every ticked channel (and the date a
 * draft lands on in the calendar). Its popover holds the date and time with
 * the timezone, the next free slot, "Remind me instead of auto-publishing",
 * and "Different time per channel" — the channels' own rows (with an opened
 * plan's per-delivery actions), shown too whenever the plan already has rows —
 * and, on a saved post still going out, "Cancel schedule on all channels".
 */
export function ComposerWhenControl({ c }: { c: ComposerView }) {
  const intl = useIntl()
  const {
    whenOpen, setWhenOpen, sharedTime, chipTime, deliveryTime, setSharedTime, showPerChannelTimes: perChannelSwitch,
    setTimePerChannel, connectors, selectedScheduleAccounts, selectedPublishAccounts, schedules,
    existingRows, conflictingScheduleRows, composerScheduleMode, scheduleMode,
    handleScheduleModeChange, toggleChannel, isChannelLocked, updateSchedule, setRowActionPending,
    isThread, newPostConnectionId, scheduleTargetErrors, isBusy, editableTimeIds, variantConnectionIds,
    preserveExistingScheduleModes, eventDate, nothingToSchedule, settledReason,
    canCancelSchedule, startCancelSchedule, cancelSchedule,
  } = c
  const hasRows = Object.keys(existingRows).length > 0
  const hasChannels = variantConnectionIds.size > 0
  // With no channel the chip is the draft's day in the calendar: its event
  // date, what Save draft keeps (a channel ticked later takes the next free
  // delivery time).
  const time = hasChannels ? sharedTime ?? deliveryTime : eventDate
  // A time per channel needs channels: with none the draft's date is the one
  // date, editable, whatever the switch was left at.
  const perChannelTimesShown = hasChannels && perChannelSwitch
  // Every ticked delivery is out or on its way: its real time, read only.
  const readOnly = perChannelTimesShown || nothingToSchedule
  const scheduling = hasChannels && !nothingToSchedule
  // Shown only: "Europe/Kyiv" for the browser's legacy "Europe/Kiev".
  const timeZone = browserTimeZoneLabel()
  const reminder = scheduleMode === "reminder" && !preserveExistingScheduleModes
  // No "Next free slot" while a ticked channel has its posting slots off.
  const slotsOn = queueOffered(variantConnectionIds, connectors)
  const nextSlot = useNextFreeSlot(whenOpen && slotsOn ? editableTimeIds.filter((id) => !existingRows[id]) : [])
  const rowConnectors = connectors.filter((connector) =>
    selectedScheduleAccounts.has(connector.id) || !!existingRows[connector.id])
  const showRows = perChannelTimesShown || hasRows

  // "Different times" only while two selected channels' times differ.
  const chipAt = hasChannels ? chipTime : eventDate
  // Read only while each channel has its own time: the fields show the chip's.
  const shownTime = perChannelTimesShown && chipAt ? chipAt : time
  const chipLabel = chipAt
    ? formatChipTime(chipAt, intl)
    : intl.formatMessage({ id: "composer.when.per_channel_chip", defaultMessage: "Different times" })

  return (
    <Popover open={whenOpen} onOpenChange={setWhenOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="outline"
          disabled={isBusy}
          data-testid="composer-when"
          aria-label={intl.formatMessage(
            { id: "composer.when.chip_label", defaultMessage: "When: {time}" },
            { time: chipLabel },
          )}
          className="h-9 gap-1.5 px-3 tabular-nums"
        >
          <CalendarDays className="size-4" aria-hidden="true" />
          <span className="truncate">{chipLabel}</span>
          {reminder && scheduling && (
            <span className="rounded bg-muted px-1 text-[10px] font-medium text-muted-foreground">
              {intl.formatMessage({ id: "composer.when.reminder_badge", defaultMessage: "Reminder" })}
            </span>
          )}
          <ChevronDown className="size-3.5 opacity-60" aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        side="top"
        data-testid="composer-when-popover"
        className="flex max-h-[min(36rem,80vh)] w-[min(26rem,calc(100vw-1.5rem))] flex-col gap-3 overflow-y-auto p-3"
      >
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center gap-2">
            <DateField
              data-testid="composer-when-date"
              aria-label={intl.formatMessage({ id: "composer.when.date", defaultMessage: "Date" })}
              value={shownTime.date}
              disabled={readOnly}
              onValueChange={(date) => setSharedTime({ ...time, date })}
              className="flex-1"
            />
            <TimeField
              data-testid="composer-when-time"
              aria-label={intl.formatMessage({ id: "composer.when.time", defaultMessage: "Time" })}
              value={shownTime.time}
              disabled={readOnly}
              onValueChange={(clock) => setSharedTime({ ...time, time: clock })}
              className="w-28"
            />
          </div>
          <p className="text-[11px] text-muted-foreground">
            {nothingToSchedule && settledReason
              ? settledReason
              : perChannelTimesShown
              ? intl.formatMessage({ id: "composer.when.per_channel_note", defaultMessage: "Each channel has its own time below." })
              : hasChannels
                ? intl.formatMessage({ id: "composer.when.timezone", defaultMessage: "Your time zone: {zone}" }, { zone: timeZone })
                : intl.formatMessage({ id: "composer.when.draft_note", defaultMessage: "The day this draft shows on in the calendar ({zone})" }, { zone: timeZone })}
          </p>
        </div>

        {nextSlot && !readOnly && (
          <button
            type="button"
            data-testid="composer-when-next-slot"
            onClick={() => setSharedTime(isoToSchedule(nextSlot))}
            className="flex items-center gap-1.5 self-start rounded-md px-1 text-xs text-spot-text hover:underline underline-offset-2 cursor-pointer"
          >
            <CalendarClock className="size-3.5" aria-hidden="true" />
            {intl.formatMessage(
              { id: "composer.when.next_slot", defaultMessage: "Next free slot ({time})" },
              { time: formatSlotTime(nextSlot, intl) },
            )}
          </button>
        )}

        {scheduling && composerScheduleMode === "mixed" && (
          // A plan whose channels have different modes keeps them until one is
          // chosen; either choice is checked against the deliveries as they are.
          <div className="flex flex-col gap-2 border-t border-line2 pt-3 text-sm" data-testid="composer-when-mixed">
            <span className="flex flex-col">
              <span>{intl.formatMessage({ id: "composer.when.remind_me", defaultMessage: "Remind me instead of auto-publishing" })}</span>
              <span className="text-[11px] text-muted-foreground">
                {intl.formatMessage({ id: "composer.when.mixed_modes", defaultMessage: "Channels keep their own modes until you choose one here." })}
              </span>
            </span>
            <div className="flex gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                data-testid="composer-when-all-auto"
                onClick={() => handleScheduleModeChange("auto")}
                className="h-8 flex-1 text-xs"
              >
                {intl.formatMessage({ id: "composer.when.all_auto", defaultMessage: "Auto-publish all" })}
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                data-testid="composer-when-all-reminder"
                onClick={() => handleScheduleModeChange("reminder")}
                className="h-8 flex-1 text-xs"
              >
                {intl.formatMessage({ id: "composer.when.all_reminder", defaultMessage: "Remind for all" })}
              </Button>
            </div>
          </div>
        )}
        {scheduling && composerScheduleMode !== "mixed" && (
          <label className="flex cursor-pointer items-start justify-between gap-3 border-t border-line2 pt-3 text-sm">
            <span className="flex flex-col">
              <span>{intl.formatMessage({ id: "composer.when.remind_me", defaultMessage: "Remind me instead of auto-publishing" })}</span>
              <span className="text-[11px] text-muted-foreground">
                {reminder
                  ? intl.formatMessage({ id: "schedule_section.help_reminder", defaultMessage: "We'll notify you at the scheduled time — you publish manually." })
                  : intl.formatMessage({ id: "schedule_section.help_auto", defaultMessage: "Postory publishes automatically at the scheduled time." })}
              </span>
            </span>
            <Switch
              data-testid="composer-when-reminder"
              checked={reminder}
              onCheckedChange={(on) => handleScheduleModeChange(on ? "reminder" : "auto")}
            />
          </label>
        )}

        {scheduling && (
          <label className="flex cursor-pointer items-center justify-between gap-3 border-t border-line2 pt-3 text-sm">
            {intl.formatMessage({ id: "composer.when.per_channel", defaultMessage: "Different time per channel" })}
            <Switch
              data-testid="composer-when-per-channel"
              checked={perChannelTimesShown}
              onCheckedChange={setTimePerChannel}
            />
          </label>
        )}

        {showRows && rowConnectors.length > 0 && (
          <div className="flex flex-col gap-2" data-testid="composer-when-rows">
            {rowConnectors.map((connector) => (
              <ScheduleAccountRow
                key={connector.id}
                connector={connector}
                isSelected={selectedScheduleAccounts.has(connector.id)}
                isPublishNow={selectedPublishAccounts.has(connector.id)}
                isThread={isThread}
                primaryAccountId={newPostConnectionId}
                schedules={schedules}
                existingRows={existingRows}
                locked={isChannelLocked(connector.id)}
                onToggleAccount={toggleChannel}
                onUpdateSchedule={(id, field, value) => {
                  if (!perChannelTimesShown) setTimePerChannel(true)
                  updateSchedule(id, field, value)
                }}
                onPublishRow={(id) => setRowActionPending({ type: "publish", id })}
                onCancelRow={(id) => setRowActionPending({ type: "cancel", id })}
                onDeleteRow={(id) => setRowActionPending({ type: "delete", id })}
                onMarkPublishedRow={(id) => setRowActionPending({ type: "markPublished", id })}
                onSkipRow={(id) => setRowActionPending({ type: "skip", id })}
                mode={composerScheduleMode === "mixed" ? existingRows[connector.id]?.mode ?? "auto" : composerScheduleMode}
                modeSelectionRequired={composerScheduleMode === "mixed" && !existingRows[connector.id]}
                validationError={scheduleTargetErrors[connector.id]}
              />
            ))}
          </div>
        )}

        {conflictingScheduleRows.length > 0 && (
          <div role="alert" className="space-y-2 rounded-md border border-destructive/40 bg-destructive/5 p-2.5">
            <p className="flex items-start gap-1.5 text-xs font-medium text-block-text">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
              {intl.formatMessage({ id: "schedule_section.conflict", defaultMessage: "This channel has more than one active delivery from an older plan. Cancel the extra delivery before saving changes." })}
            </p>
            {conflictingScheduleRows.map((row) => {
              const connector = connectors.find((item) => item.id === row.socialConnectionId)
              return (
                <div key={row.id} className="flex items-center gap-2 rounded-md bg-card px-2 py-1.5 text-xs">
                  <span className="min-w-0 flex-1 truncate">
                    {connector?.platform_username
                      ? accountLabel(connector)
                      : intl.formatMessage({ id: "schedule_section.account_fallback", defaultMessage: "Channel" })}
                    {" · "}
                    {row.mode === "reminder"
                      ? intl.formatMessage({ id: "schedule_section.row_reminder", defaultMessage: "Reminder" })
                      : intl.formatMessage({ id: "schedule_section.mode_auto", defaultMessage: "Auto-publish" })}
                  </span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setRowActionPending({ type: "cancel", id: row.id })}
                    className={cn("h-7 text-block-text hover:text-block-text")}
                  >
                    <Ban className="size-3.5" /> {intl.formatMessage({ id: "schedule_section.cancel_extra", defaultMessage: "Cancel extra" })}
                  </Button>
                </div>
              )
            })}
          </div>
        )}

        {canCancelSchedule && (
          // Held at the popover's foot while the rows scroll: always in sight.
          <div className="sticky -bottom-3 -mx-3 -mb-3 mt-auto border-t border-line2 bg-card px-3 py-2.5">
            <Button
              type="button"
              variant="outline"
              size="sm"
              data-testid="composer-when-cancel-schedule"
              disabled={isBusy || cancelSchedule.busy}
              onClick={() => {
                setWhenOpen(false)
                startCancelSchedule()
              }}
              className="h-8 w-full text-xs"
            >
              <CalendarX2 className="size-3.5" aria-hidden="true" />
              {intl.formatMessage({ id: "composer.when.cancel_schedule_all", defaultMessage: "Cancel schedule on all channels" })}
            </Button>
          </div>
        )}
      </PopoverContent>
    </Popover>
  )
}
