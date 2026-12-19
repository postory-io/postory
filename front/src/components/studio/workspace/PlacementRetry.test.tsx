/**
 * A Studio card whose thread failed after part 1 (`placement.partial`) offers only
 * the Retry that resumes the original publish — the failed task's own id goes back
 * as `retry_task_ids`, so part 1 is never posted again.
 * A card that failed whole says Retry, as the posts list card does:
 * a failed Publish now resumes; a failed scheduled delivery goes back in
 * the queue a minute out; nothing to retry opens the editor.
 */
import { act, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, expect, it, vi } from "vitest"
import { resetPostFailureGroups } from "@/components/post/PostFailureGroupSource"
import { renderWith } from "@/test/render/providers"
import type { PublishFailureGroup } from "@/services/publish-tasks"
import { PlacementRetry } from "./PlacementRetry"

const publish = vi.hoisted(() => ({ dispatchBatch: vi.fn(async () => true) }))
vi.mock("@/components/PublishTaskProvider", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/components/PublishTaskProvider")>(),
  usePublishTask: () => ({
    dispatchPublish: vi.fn(), dispatchBatch: publish.dispatchBatch, activeCount: 0, activeConnectionIdsByPost: {},
  }),
}))
const rows = vi.hoisted(() => ({
  list: vi.fn(async () => ({ scheduledPosts: [] as unknown[] })),
  update: vi.fn(async () => ({})),
}))
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/scheduled-posts")>(),
  listScheduledPosts: rows.list,
  updateScheduledPost: rows.update,
}))
vi.mock("@/services/publish-tasks", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/publish-tasks")>(),
  getPublishFailures: vi.fn(async () => ({ groups: [] })),
}))

const group = {
  post_id: "shadow-1",
  post_status: "session_shadow",
  tasks: [{
    task_id: "publish-task-1", status: "failed", platform: "x", publish_task_id: "task-1",
    connection_id: "conn-x", published_part_count: 1, part_count: 2,
  }],
} as unknown as PublishFailureGroup

beforeEach(() => {
  publish.dispatchBatch.mockClear()
  rows.list.mockClear()
  rows.update.mockClear()
  resetPostFailureGroups([group])
})

it("resumes the failed publish of the card's post, then has the board read it again", async () => {
  const onRetried = vi.fn()
  renderWith(<PlacementRetry postId="shadow-1" partial onRetried={onRetried} />, {})

  await userEvent.click(screen.getByRole("button", { name: "Retry the rest" }))

  expect(publish.dispatchBatch).toHaveBeenCalledWith("shadow-1", ["conn-x"], undefined, ["task-1"])
  expect(onRetried).toHaveBeenCalled()
})

it("draws nothing when the post has no open failure to resume", async () => {
  resetPostFailureGroups([])
  renderWith(<PlacementRetry postId="shadow-1" partial />, {})
  await act(async () => {}) // the card's read of the open failures lands
  expect(screen.queryByRole("button", { name: "Retry the rest" })).toBeNull()
})

it("a whole failure says Retry and resumes a failed Publish now", async () => {
  renderWith(<PlacementRetry postId="shadow-1" />, {})
  await userEvent.click(await screen.findByRole("button", { name: "Retry" }))
  expect(publish.dispatchBatch).toHaveBeenCalledWith("shadow-1", ["conn-x"], undefined, ["task-1"])
  expect(rows.update).not.toHaveBeenCalled()
})

it("a failed scheduled delivery goes back in the queue a minute out, its approved copy kept", async () => {
  resetPostFailureGroups([])
  rows.list.mockResolvedValueOnce({ scheduledPosts: [
    { id: "row-1", status: "failed", scheduledAt: "2026-11-27T10:00:00Z" },
    { id: "row-2", status: "cancelled", scheduledAt: "2026-11-27T10:00:00Z" },
  ] })
  const onRetried = vi.fn()
  renderWith(<PlacementRetry postId="draft-1" onRetried={onRetried} />, {})
  await userEvent.click(await screen.findByRole("button", { name: "Retry" }))
  expect(rows.list).toHaveBeenCalledWith({ postId: "draft-1" })
  expect(rows.update).toHaveBeenCalledTimes(1)
  expect(rows.update).toHaveBeenCalledWith("row-1", expect.objectContaining({
    keepApprovedCopy: true, expectStatus: "failed", expectScheduledAt: "2026-11-27T10:00:00Z",
  }))
  expect(onRetried).toHaveBeenCalled()
  expect(publish.dispatchBatch).not.toHaveBeenCalled()
})

it("nothing left to retry opens the editor", async () => {
  resetPostFailureGroups([])
  const onFallback = vi.fn()
  renderWith(<PlacementRetry postId="draft-1" onFallback={onFallback} />, {})
  await userEvent.click(await screen.findByRole("button", { name: "Retry" }))
  expect(onFallback).toHaveBeenCalled()
  expect(rows.update).not.toHaveBeenCalled()
})
