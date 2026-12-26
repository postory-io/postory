/**
 * The list card's Reschedule: the quick time pick moves a
 * post's deliveries together only when they share one time. Queue gives each
 * account its own slot, and the quick pick pulled them all onto the earliest.
 */
import { beforeEach, describe, expect, it, vi } from "vitest"
import userEvent from "@testing-library/user-event"

import { makePost, makeScheduledPost, makeThreadsConnector, makeXConnector } from "@/test/factories"
import { renderWithProviders, screen, waitFor } from "@/test/render"
import { ApiError } from "@/services/api"
import { scheduleDeliveries, updateDeliveryPlan, updateScheduledPost } from "@/services/scheduled-posts"

import { PostCardListPrimary } from "./PostCardListPrimary"
import type { PostCardActions } from "./usePostCardActions"

vi.mock("@/hooks/useReferenceData", () => ({ useReferenceData: () => ({ data: undefined }) }))
vi.mock("@/services/scheduled-posts", () => ({
  updateScheduledPost: vi.fn(async () => ({})),
  updateDeliveryPlan: vi.fn(async () => ({})),
  scheduleDeliveries: vi.fn(),
}))

const x = makeXConnector({ id: "conn-a" })
const threads = makeThreadsConnector({ id: "conn-b" })
const TUE = "2099-01-13T09:00:00Z"
const WED = "2099-01-14T17:00:00Z"

const card = (xAt: string, threadsAt: string) => {
  const setIsScheduleOpen = vi.fn()
  renderWithProviders(
    <PostCardListPrimary
      action="reschedule"
      post={makePost({ id: "p1", status: "scheduled" })}
      rows={[
        makeScheduledPost({ id: "r1", postId: "p1", status: "pending", scheduledAt: xAt, socialConnectionId: x.id }),
        makeScheduledPost({ id: "r2", postId: "p1", status: "pending", scheduledAt: threadsAt, socialConnectionId: threads.id }),
      ]}
      accountIds={[x.id, threads.id]}
      connectors={[x, threads]}
      actions={{ setIsScheduleOpen, onPostChange: vi.fn() } as unknown as PostCardActions}
      onXLink={() => false}
    />,
  )
  return setIsScheduleOpen
}

beforeEach(() => vi.clearAllMocks())

describe("Reschedule on a post queued on two accounts", () => {
  it("at different times opens the composer and moves nothing", async () => {
    const setIsScheduleOpen = card(TUE, WED)
    await userEvent.click(screen.getByTestId("queue-main"))
    expect(setIsScheduleOpen).toHaveBeenCalledWith(true)
    expect(screen.queryByTestId("quick-reschedule")).toBeNull()
    expect(updateDeliveryPlan).not.toHaveBeenCalled()
    expect(updateScheduledPost).not.toHaveBeenCalled()
  })

  // One instant, however each row spells it.
  it.each([TUE, "2099-01-13T09:00:00.000+00:00"])("at one time (%s) opens the quick pick and moves both", async (same) => {
    const user = userEvent.setup()
    const setIsScheduleOpen = card(TUE, same)
    await user.click(screen.getByTestId("queue-main"))
    const time = await screen.findByTestId("quick-reschedule-time")
    expect(setIsScheduleOpen).not.toHaveBeenCalled()
    await user.clear(time)
    await user.type(time, "23:45")
    await user.click(screen.getByTestId("quick-reschedule-submit"))
    await waitFor(() => expect(updateDeliveryPlan).toHaveBeenCalledTimes(1))
    const [postId, plan] = vi.mocked(updateDeliveryPlan).mock.calls[0]
    expect(postId).toBe("p1")
    expect(plan.update.map((row) => row.scheduledPostId)).toEqual(["r1", "r2"])
    expect(new Set(plan.update.map((row) => row.scheduledAt)).size).toBe(1)
  })
})

describe("Queue on a post that lacks a setting its network asks for", () => {
  it.each([["setting_required", 1], ["file_too_big", 0]])("%s opens the composer %i time(s)", async (code, opened) => {
    vi.mocked(scheduleDeliveries).mockRejectedValue(new ApiError(400, "Choose who can view it.", { body: { code } }))
    const setIsScheduleOpen = vi.fn()
    renderWithProviders(
      <PostCardListPrimary
        action="queue" post={makePost({ id: "p1", status: "draft" })} rows={[]} accountIds={[x.id]} connectors={[x]}
        actions={{ setIsScheduleOpen, onPostChange: vi.fn(), guardReview: (run: () => Promise<void>) => run } as unknown as PostCardActions}
        onXLink={() => false}
      />,
    )
    await userEvent.click(screen.getByTestId("queue-main"))
    await waitFor(() => expect(scheduleDeliveries).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.getByTestId("queue-main")).toBeEnabled())
    expect(setIsScheduleOpen).toHaveBeenCalledTimes(opened)
  })
})
