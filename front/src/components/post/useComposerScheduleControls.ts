import { useIntl } from "react-intl"
import { toast } from "sonner"
import { blocksBulkModeChange } from "@/components/post/composerScheduleDiff"
import type { ScheduledPost, ScheduledPostMode } from "@/types/scheduled-post"
import { isoToSchedule } from "@/components/post/composerScheduleSeed"
import type { AccountSchedule } from "@/components/post/accountSchedule"
import type { ComposerThreadStage } from "@/components/post/composerContext"

/**
 * The plan's controls under the channel row and the date chip: the delivery
 * mode, ticking a channel (with its row's own confirms in edit mode), and a
 * channel's own time. An account that needs a reconnect is never refused here:
 * the footer names it as the reason auto-publish is blocked (a reminder goes).
 */
export function useComposerScheduleControls(ctx: ComposerThreadStage) {
  const {
    setHasPendingEdits, selectedPublishAccounts, scheduleMode, setScheduleMode,
    preserveExistingScheduleModes, setPreserveExistingScheduleModes, selectedScheduleAccounts,
    setSelectedScheduleAccounts, setSchedules, existingRows, setRowActionPending, deliveryTime,
  } = ctx
  const intl = useIntl()

  const handleScheduleModeChange = (nextMode: ScheduledPostMode) => {
    if (nextMode === scheduleMode && !preserveExistingScheduleModes) return

    // Only a delivery that is due or already in flight can block a mode switch.
    // Published, cancelled and skipped rows are history — their mode is a fact
    // about the past, and letting them veto the switch meant a pending row's
    // mode could never be changed after a partial publish.
    const blockedByLiveRows = [...selectedScheduleAccounts]
      .map((id) => existingRows[id])
      .filter((row): row is ScheduledPost => !!row && blocksBulkModeChange(row, nextMode))
    if (blockedByLiveRows.length > 0) {
      toast.error(
        intl.formatMessage({ id: "composer.toast.resolve_due_before_mode", defaultMessage: "Resolve or reschedule due and in-progress deliveries before changing every channel's mode." }),
      )
      return
    }

    setHasPendingEdits(true)
    setScheduleMode(nextMode)
    setPreserveExistingScheduleModes(false)
  }

  /**
   * Tick or untick a channel. A new one gets `at`, else the footer's time.
   * Returns whether the selection changed now (an existing delivery's untick
   * waits on its confirm instead).
   */
  const toggleScheduleAccountAt = (connectorId: string, at?: AccountSchedule): boolean => {
    if (preserveExistingScheduleModes && !selectedScheduleAccounts.has(connectorId)) {
      toast.error(intl.formatMessage({ id: "composer.toast.choose_mode_before_adding", defaultMessage: "Choose Auto-publish or Remind to post before adding another channel." }))
      return false
    }

    // Publish now holds its accounts until its confirm settles.
    if (!selectedScheduleAccounts.has(connectorId) && selectedPublishAccounts.has(connectorId)) {
      return false
    }

    // Unticking an existing delivery is never a silent "deleted on save":
    // an active one asks to cancel it now (the row's own Cancel), a reminder
    // the user walks away from was missed (skip), and a failed one that
    // already put parts on the platform asks before its only record goes.
    // Published/publishing rows are history; the channel row keeps them ticked.
    if (selectedScheduleAccounts.has(connectorId)) {
      const existing = existingRows[connectorId]
      if (existing && existing.mode === "reminder" && ["pending", "reminded"].includes(existing.status)) {
        setRowActionPending({ type: "skip", id: existing.id, leaving: true })
        return false
      }
      if (
        existing &&
        (existing.status === "pending" ||
          existing.status === "publishing" ||
          existing.status === "reminded")
      ) {
        setRowActionPending({ type: "cancel", id: existing.id, leaving: true })
        return false
      }
      if (existing && existing.status === "failed" && (existing.publishedPartCount ?? 0) > 0) {
        setRowActionPending({ type: "detach", id: existing.id, leaving: true })
        return false
      }
    }

    setHasPendingEdits(true)
    const adding = !selectedScheduleAccounts.has(connectorId)
    setSelectedScheduleAccounts((prev) => {
      const next = new Set(prev)
      if (next.has(connectorId)) next.delete(connectorId)
      else next.add(connectorId)
      return next
    })
    if (adding) setSchedules((s) => ({ ...s, [connectorId]: at ?? deliveryTime }))
    return true
  }

  const toggleScheduleAccount = (connectorId: string) => toggleScheduleAccountAt(connectorId)

  const updateSchedule = (connectorId: string, field: "date" | "time", value: string) => {
    setHasPendingEdits(true)
    setSchedules((prev) => ({
      ...prev,
      [connectorId]: {
        ...(prev[connectorId] ?? { date: "", time: "" }),
        [field]: value,
      },
    }))
  }

  /** A next-free-slot pick: the channel is scheduled at that slot. */
  const scheduleAtSlot = (connectorId: string, iso: string) => {
    const at = isoToSchedule(iso)
    if (!selectedScheduleAccounts.has(connectorId)) {
      toggleScheduleAccountAt(connectorId, at)
      return
    }
    setHasPendingEdits(true)
    setSchedules((previous) => ({ ...previous, [connectorId]: at }))
  }

  return {
    handleScheduleModeChange, toggleScheduleAccount, toggleScheduleAccountAt, updateSchedule,
    scheduleAtSlot,
  }
}
