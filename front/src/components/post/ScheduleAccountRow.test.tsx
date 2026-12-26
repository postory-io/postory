/**
 * One row = one durable delivery of one post to one account. Everything asserted
 * here is a decision the user makes from this row alone: whether the delivery is
 * still cancellable, whether a past time will be rejected on save, and whether a
 * checkbox that looks clickable actually is.
 *
 * `renderedAt` is captured once on mount, so the clock is frozen for the whole
 * render rather than per assertion.
 */
import { afterEach, describe, expect, test, vi } from "vitest"

import {
  cancelRequestedScheduledPost,
  expiredConnector,
  failedScheduledPost,
  makeConnector,
  makeScheduledPost,
  makeThreadsConnector,
  makeXConnector,
  publishedScheduledPost,
  publishingScheduledPost,
  remindedScheduledPost,
} from "@/test/factories"
import { fireEvent, renderWithProviders, screen, userEvent } from "@/test/render"
import { AT_DATE, backendIso, freezeAt, type FreezeHandle } from "@/test/support/time"
import type { ScheduledPost } from "@/types/scheduled-post"

import { hintOf } from "@/test/support/hint"

import { isoToSchedule } from "@/components/post/composerScheduleSeed"
import { ScheduleAccountRow } from "./ScheduleAccountRow"
import type { AccountSchedule } from "./accountSchedule"

const alice = makeXConnector({ platform_username: "alice" })

/** AT is 2026-07-15T10:30:00Z; the row reads LOCAL wall-clock from the inputs. */
const FUTURE: AccountSchedule = { date: "2026-08-01", time: "09:30" }
const PAST: AccountSchedule = { date: "2026-07-01", time: "09:30" }

let clock: FreezeHandle | null = null

afterEach(() => {
  clock?.restore()
  clock = null
})

function renderRow(props: Partial<React.ComponentProps<typeof ScheduleAccountRow>> = {}) {
  const onToggleAccount = vi.fn()
  const onUpdateSchedule = vi.fn()
  const onPublishRow = vi.fn()
  const onCancelRow = vi.fn()
  const onDeleteRow = vi.fn()
  const onMarkPublishedRow = vi.fn()
  const onSkipRow = vi.fn()
  const connector = props.connector ?? alice
  const result = renderWithProviders(
    <ScheduleAccountRow
      connector={connector}
      isSelected
      isPublishNow={false}
      isThread={false}
      primaryAccountId={connector.id}
      schedules={{ [connector.id]: FUTURE }}
      onToggleAccount={onToggleAccount}
      onUpdateSchedule={onUpdateSchedule}
      onPublishRow={onPublishRow}
      onCancelRow={onCancelRow}
      onDeleteRow={onDeleteRow}
      onMarkPublishedRow={onMarkPublishedRow}
      onSkipRow={onSkipRow}
      mode="auto"
      {...props}
    />,
  )
  return {
    ...result,
    onToggleAccount,
    onUpdateSchedule,
    onPublishRow,
    onCancelRow,
    onDeleteRow,
    onMarkPublishedRow,
    onSkipRow,
  }
}

/** An existing row whose stored instant is the byte-identical re-serialization of `sch`. */
function existingAt(sch: AccountSchedule, overrides: Partial<ScheduledPost> = {}) {
  return {
    [alice.id]: makeScheduledPost({
      socialConnectionId: alice.id,
      scheduledAt: new Date(`${sch.date}T${sch.time}:00`).toISOString(),
      ...overrides,
    }),
  }
}

const dateInput = () => screen.getByLabelText(/schedule date for @alice/i)
const timeInput = () => screen.getByLabelText(/schedule time for @alice/i)

describe("ScheduleAccountRow", () => {
  test("an unselected account exposes no date or time controls to fill in", () => {
    renderRow({ isSelected: false })

    expect(screen.queryByLabelText(/schedule date/i)).toBeNull()
    expect(screen.queryByLabelText(/schedule time/i)).toBeNull()
  })

  test("a selected account gets account-named date and time inputs floored at today", () => {
    clock = freezeAt(AT_DATE)
    renderRow()

    expect(dateInput()).toHaveValue("2026-08-01")
    expect(dateInput()).toHaveAttribute("min", "2026-07-15")
    expect(timeInput()).toHaveValue("09:30")
  })

  test("picking today also floors the time input, so a past hour cannot be chosen", () => {
    clock = freezeAt(AT_DATE)
    const today = { date: "2026-07-15", time: "18:00" }
    renderRow({ schedules: { [alice.id]: today } })

    expect(timeInput()).toHaveAttribute("min")
  })

  test("a future day leaves the time unconstrained — every hour of it is valid", () => {
    clock = freezeAt(AT_DATE)
    renderRow()

    expect(timeInput()).not.toHaveAttribute("min")
  })

  test("a brand-new row in the past is flagged before the user can save it", () => {
    clock = freezeAt(AT_DATE)
    renderRow({ schedules: { [alice.id]: PAST } })

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Pick a time in the future to schedule this post.",
    )
    expect(timeInput()).toHaveAttribute("aria-invalid", "true")
    expect(dateInput()).toHaveAttribute("aria-invalid", "true")
  })

  test("an already-published row shows its permalink instead of a past-time error", () => {
    clock = freezeAt(AT_DATE)
    renderRow({
      schedules: { [alice.id]: PAST },
      existingRows: {
        [alice.id]: publishedScheduledPost({
          socialConnectionId: alice.id,
          // The stored instant is PAST read as local time, so the row is untouched in any TZ.
          scheduledAt: backendIso(new Date(`${PAST.date}T${PAST.time}:00`)),
          platformPostUrl: "https://x.com/alice/status/1",
        }),
      },
    })

    expect(screen.queryByText(/pick a time in the future/i)).toBeNull()
    expect(screen.getByRole("link", { name: /view on x/i })).toHaveAttribute(
      "href",
      "https://x.com/alice/status/1",
    )
  })

  test("an untouched past row is not flagged when its stored instant re-serializes identically", () => {
    // The row only warns about times the user is about to WRITE. An existing row
    // the user never touched is not a write.
    clock = freezeAt(AT_DATE)
    renderRow({ schedules: { [alice.id]: PAST }, existingRows: existingAt(PAST) })

    expect(screen.queryByText(/pick a time in the future/i)).toBeNull()
  })

  test.each([
    ["+00:00 offset", (iso: string) => iso.replace(".000Z", "+00:00")],
    ["no milliseconds", (iso: string) => iso.replace(".000Z", "Z")],
    ["microsecond precision", (iso: string) => iso.replace(".000Z", ".123456Z")],
  ])(
    "an untouched row is still untouched when the backend spells the instant with %s",
    (_label, spell) => {
      // Was DEFECT F1: `scheduledAt` arrives as FastAPI serialized it while the
      // composer re-serializes to ".000Z", so a string compare called an
      // identical instant "changed" and put an error on a row nobody edited.
      clock = freezeAt(AT_DATE)
      const wireFormat = spell(new Date(`${PAST.date}T${PAST.time}:00`).toISOString())
      renderRow({
        schedules: { [alice.id]: PAST },
        existingRows: existingAt(PAST, { scheduledAt: wireFormat }),
      })

      expect(screen.queryByText(/pick a time in the future/i)).toBeNull()
    },
  )

  test("a published row can be given a new time, and says the old delivery stays", () => {
    clock = freezeAt(AT_DATE)
    renderRow({
      schedules: { [alice.id]: FUTURE },
      existingRows: {
        [alice.id]: publishedScheduledPost({
          socialConnectionId: alice.id,
          scheduledAt: backendIso(new Date("2026-07-01T09:30:00Z")),
        }),
      },
    })

    expect(dateInput()).toBeEnabled()
    expect(timeInput()).toBeEnabled()
    expect(screen.getByText(/schedule again/i)).toBeInTheDocument()
  })

  test("a published row left at its own past time is neither an error nor a reschedule", () => {
    clock = freezeAt(AT_DATE)
    renderRow({
      schedules: { [alice.id]: PAST },
      existingRows: existingAt(PAST, { status: "published" }),
    })

    expect(screen.queryByText(/pick a time in the future/i)).toBeNull()
    expect(screen.queryByText(/schedule again/i)).toBeNull()
  })

  test("a published row given a PAST time is flagged — a new delivery still needs a future slot", () => {
    clock = freezeAt(AT_DATE)
    renderRow({
      schedules: { [alice.id]: { date: "2026-07-02", time: "08:00" } },
      existingRows: existingAt(PAST, { status: "published" }),
    })

    expect(screen.getByRole("alert")).toHaveTextContent("Pick a time in the future")
  })

  test("a published row shows when it went out, next to its badge", () => {
    clock = freezeAt(AT_DATE)
    renderRow({
      schedules: { [alice.id]: PAST },
      existingRows: existingAt(PAST, {
        status: "published",
        publishedAt: backendIso(new Date("2026-07-01T09:35:00Z")),
      }),
    })

    expect(screen.getByText(/Jul 1/)).toBeInTheDocument()
  })

  test("an existing delivery on a reconnect-required account can still be unchecked", async () => {
    // Freezing the row's checkbox froze the whole plan: no other account's time
    // could be saved until this one was reconnected or destroyed.
    const user = userEvent.setup()
    const stale = expiredConnector({ platform: "x", platform_username: "stale" })
    const { onToggleAccount } = renderRow({
      connector: stale,
      primaryAccountId: stale.id,
      schedules: { [stale.id]: FUTURE },
      existingRows: {
        [stale.id]: makeScheduledPost({ socialConnectionId: stale.id, status: "pending" }),
      },
    })

    const checkbox = screen.getByRole("checkbox", { name: /schedule @stale/i })
    expect(checkbox).toBeEnabled()
    await user.click(checkbox)
    expect(onToggleAccount).toHaveBeenCalledWith(stale.id)
    expect(
      screen.getByText(/reconnect to change this delivery/i),
    ).toBeInTheDocument()
  })

  test("Publish now is disabled on a reconnect-required account instead of lying", async () => {
    const user = userEvent.setup()
    const stale = expiredConnector({ platform: "x", platform_username: "stale" })
    const { onPublishRow } = renderRow({
      connector: stale,
      primaryAccountId: stale.id,
      schedules: { [stale.id]: FUTURE },
      existingRows: {
        [stale.id]: failedScheduledPost("Token expired", { socialConnectionId: stale.id }),
      },
    })

    const play = screen.getByRole("button", { name: "Publish now" })
    expect(play).toBeDisabled()
    await user.click(play)
    expect(onPublishRow).not.toHaveBeenCalled()
  })

  test("a reminder row offers Publish now, Mark posted and Skip, labelled, each with its longer sense", async () => {
    const user = userEvent.setup()
    const row = remindedScheduledPost({ socialConnectionId: alice.id })
    const { onPublishRow, onMarkPublishedRow, onSkipRow } = renderRow({
      existingRows: { [alice.id]: row },
      mode: "reminder",
    })

    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull()
    // A reminder's Publish now spends a credit to post it for the user: its tooltip says so.
    expect(hintOf(screen.getByRole("button", { name: "Publish now" }))).toBe("Publish for me now")
    await user.click(screen.getByRole("button", { name: "Publish now" }))
    expect(onPublishRow).toHaveBeenCalledWith(row.id)
    await user.click(screen.getByRole("button", { name: "Mark posted" }))
    expect(onMarkPublishedRow).toHaveBeenCalledWith(row.id)
    await user.click(screen.getByRole("button", { name: "Skip" }))
    expect(onSkipRow).toHaveBeenCalledWith(row.id)
  })

  // The bare ▷ and ⊘ read as nothing. Labelled, with the longer sense on hover.
  test("an auto row keeps a labelled Cancel and never offers the reminder actions", () => {
    renderRow({
      existingRows: {
        [alice.id]: makeScheduledPost({ socialConnectionId: alice.id, status: "pending" }),
      },
    })

    expect(hintOf(screen.getByRole("button", { name: "Cancel" }))).toBe("Cancel this channel's delivery")
    expect(hintOf(screen.getByRole("button", { name: "Publish now" }))).toBe("Publish to this channel now")
    expect(screen.queryByRole("button", { name: "Mark posted" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Skip" })).toBeNull()
  })

  test("a thread that failed mid-chain says how many parts are already live", () => {
    clock = freezeAt(AT_DATE)
    renderRow({
      existingRows: {
        [alice.id]: failedScheduledPost("Platform rejected part 2", {
          socialConnectionId: alice.id,
          isThread: true,
          postParts: ["one", "two", "three"],
          publishedPartCount: 1,
        }),
      },
    })

    expect(screen.getByText(/1 of 3 parts posted/i)).toBeInTheDocument()
  })

  test("once cancellation is requested the row is frozen and says so, with no second Cancel", () => {
    renderRow({
      existingRows: {
        [alice.id]: cancelRequestedScheduledPost({ socialConnectionId: alice.id }),
      },
    })

    expect(screen.getByRole("checkbox", { name: /schedule @alice/i })).toBeDisabled()
    expect(screen.getByRole("status")).toHaveTextContent("Cancellation requested")
    expect(screen.getByText(/cancellation has already been requested/i)).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull()
  })

  test("a publishing row can still be cancelled but not force-published again", async () => {
    const user = userEvent.setup()
    const row = publishingScheduledPost({ socialConnectionId: alice.id })
    const { onCancelRow } = renderRow({ existingRows: { [alice.id]: row } })

    expect(screen.queryByRole("button", { name: "Publish now" })).toBeNull()
    await user.click(screen.getByRole("button", { name: "Cancel" }))
    expect(onCancelRow).toHaveBeenCalledWith(row.id)
  })

  test("a TikTok upload delivered to the user's inbox reads so, as the calendar card does", () => {
    const row = publishedScheduledPost({ socialConnectionId: alice.id, tiktokInbox: true, platformPostUrl: null })
    renderRow({ existingRows: { [alice.id]: row } })

    expect(screen.getByText("Sent to your TikTok inbox")).toBeInTheDocument()
    expect(screen.queryByText("Published")).toBeNull()
    expect(screen.queryByRole("link")).toBeNull()
  })

  test("a published row is unticked until it is picked again, and a click picks it", async () => {
    const user = userEvent.setup()
    const row = publishedScheduledPost({ socialConnectionId: alice.id })
    const { onToggleAccount } = renderRow({ existingRows: { [alice.id]: row }, schedules: { [alice.id]: isoToSchedule(row.scheduledAt) } })

    expect(screen.getByRole("checkbox")).not.toBeChecked()
    await user.click(screen.getByRole("checkbox"))
    expect(onToggleAccount).toHaveBeenCalledWith(alice.id)
  })

  test("a pending row offers Publish and Cancel, never Remove — removing would lose the delivery silently", () => {
    renderRow({
      existingRows: {
        [alice.id]: makeScheduledPost({ socialConnectionId: alice.id, status: "pending" }),
      },
    })

    expect(screen.getByRole("button", { name: "Publish now" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull()
  })

  test("a failed row words its failure code and offers retry or removal", () => {
    // Frozen for the same reason as every other row here: `FUTURE` is only
    // future relative to AT, and an unfrozen clock eventually adds a second
    // "pick a time in the future" alert that this assertion does not expect.
    clock = freezeAt(AT_DATE)
    renderRow({
      existingRows: {
        [alice.id]: failedScheduledPost("client_error", {
          socialConnectionId: alice.id,
        }),
      },
    })

    expect(screen.getByRole("alert")).toHaveTextContent("The platform rejected this post. Check its text and media, then retry.")
    expect(screen.getByRole("button", { name: "Publish now" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Remove" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull()
  })

  test.each(["cancelled", "skipped"] as const)(
    "a %s row can only be removed — there is nothing left to cancel or publish",
    (status) => {
      renderRow({
        existingRows: {
          [alice.id]: makeScheduledPost({ socialConnectionId: alice.id, status }),
        },
      })

      expect(screen.getByRole("button", { name: "Remove" })).toBeInTheDocument()
      expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull()
      expect(screen.queryByRole("button", { name: "Publish now" })).toBeNull()
    },
  )

  test("a retrying row reports which attempt failed and when the next one lands", () => {
    renderRow({
      existingRows: {
        [alice.id]: publishingScheduledPost({
          socialConnectionId: alice.id,
          retryCount: 2,
          nextRetryAt: backendIso(new Date(AT_DATE.getTime() + 15 * 60_000)),
        }),
      },
    })

    const status = screen.getByRole("status")
    expect(status).toHaveTextContent("Attempt 2 failed")
    expect(status).toHaveTextContent(/next retry:/i)
  })

  test("an account claimed by Publish now reads unchecked and explains where to release it", () => {
    renderRow({ isPublishNow: true, isSelected: true })

    const checkbox = screen.getByRole("checkbox", { name: /schedule @alice/i })
    expect(checkbox).toBeDisabled()
    expect(checkbox).not.toBeChecked()
    expect(screen.getByText("Publish now")).toBeInTheDocument()
    expect(
      screen.getByText(/uncheck it there to schedule it instead/i),
    ).toBeInTheDocument()
  })

  test("in thread mode a non-primary account remains selectable", async () => {
    const user = userEvent.setup()
    const bob = makeThreadsConnector({ platform_username: "bob" })
    const { onToggleAccount } = renderRow({
      connector: bob,
      isThread: true,
      primaryAccountId: alice.id,
      schedules: { [bob.id]: FUTURE },
    })

    const checkbox = screen.getByRole("checkbox", { name: /schedule @bob/i })
    expect(checkbox).toBeEnabled()
    await user.click(checkbox)
    expect(onToggleAccount).toHaveBeenCalledWith(bob.id)
  })

  test("a reconnect-required account in auto mode keeps its inputs read-only and says why", () => {
    const stale = expiredConnector({ platform: "x", platform_username: "stale" })
    renderRow({
      connector: stale,
      primaryAccountId: stale.id,
      schedules: { [stale.id]: FUTURE },
      mode: "auto",
    })

    expect(screen.getByLabelText(/schedule date for @stale/i)).toBeDisabled()
    expect(screen.getByLabelText(/schedule time for @stale/i)).toBeDisabled()
    expect(
      screen.getByText("Reconnect this channel before saving changes to its automatic schedule."),
    ).toBeInTheDocument()
  })

  test("the same account IS selectable in reminder mode — a nudge needs no platform credentials", () => {
    const stale = expiredConnector({ platform: "x", platform_username: "stale" })
    renderRow({
      connector: stale,
      primaryAccountId: stale.id,
      schedules: { [stale.id]: FUTURE },
      mode: "reminder",
    })

    expect(screen.getByRole("checkbox", { name: /schedule @stale/i })).toBeEnabled()
    expect(screen.getByRole("button", { name: "Reconnect" })).toBeInTheDocument()
  })

  test("a mixed-mode row that has not picked a mode cannot be checked yet", () => {
    renderRow({ modeSelectionRequired: true, isSelected: false })

    expect(screen.getByRole("checkbox", { name: /schedule @alice/i })).toBeDisabled()
    expect(
      screen.getByText("Choose Auto-publish or Remind to post before adding another channel."),
    ).toBeInTheDocument()
  })

  test("firing a change on a disabled checkbox still does not toggle the account", () => {
    // The handler guards itself rather than trusting the DOM's disabled state,
    // because Radix renders a button and a synthetic click can reach it.
    const { onToggleAccount } = renderRow({ isPublishNow: true })

    fireEvent.click(screen.getByRole("checkbox", { name: /schedule @alice/i }))

    expect(onToggleAccount).not.toHaveBeenCalled()
  })

  test("editing the date reports the raw input value once, leaving parsing to the composer", () => {
    const { onUpdateSchedule } = renderRow()

    fireEvent.change(dateInput(), { target: { value: "2026-09-09" } })

    expect(onUpdateSchedule).toHaveBeenCalledTimes(1)
    expect(onUpdateSchedule).toHaveBeenCalledWith(alice.id, "date", "2026-09-09")
  })

  test("clearing the time reports the empty string, which the composer must survive", () => {
    // Native <input type=time> fires change with "" when cleared — this is the
    // input that used to reach `new Date("2026-08-01T:00").toISOString()`.
    const { onUpdateSchedule } = renderRow()

    fireEvent.change(timeInput(), { target: { value: "" } })

    expect(onUpdateSchedule).toHaveBeenCalledWith(alice.id, "time", "")
  })

  test("a content or media error renders on the row and leaves a valid date and time alone", () => {
    // See above: without the freeze this row grows a past-time alert once the
    // real clock passes `FUTURE`, and `getByRole("alert")` stops being unique.
    clock = freezeAt(AT_DATE)
    renderRow({ validationError: "X supports at most 4 images" })

    expect(screen.getByRole("alert")).toHaveTextContent("X supports at most 4 images")
    expect(dateInput()).not.toHaveAttribute("aria-invalid")
    expect(timeInput()).not.toHaveAttribute("aria-invalid")
    expect(dateInput()).not.toHaveAttribute("aria-describedby")
  })

  test("a publishing upload the network takes over several runs says what it waits on; any other publishing row does not", () => {
    const youtube = makeConnector({ platform: "youtube", platform_username: "chan" })
    const row = (o: Partial<ScheduledPost>) => ({ [youtube.id]: publishingScheduledPost({ socialConnectionId: youtube.id, ...o }) })

    const { unmount } = renderRow({ connector: youtube, existingRows: row({ deliveryStage: "daily_limit" }) })
    expect(screen.getByTestId("schedule-row-stage")).toHaveTextContent("Waiting for YouTube's daily upload limit")
    unmount()

    const second = renderRow({ connector: youtube, existingRows: row({ deliveryStage: "uploading" }) })
    expect(screen.getByTestId("schedule-row-stage")).toHaveTextContent("Uploading to YouTube…")
    second.unmount()

    renderRow({ connector: alice, existingRows: { [alice.id]: publishingScheduledPost({ socialConnectionId: alice.id }) } })
    expect(screen.queryByTestId("schedule-row-stage")).toBeNull()
  })
})
