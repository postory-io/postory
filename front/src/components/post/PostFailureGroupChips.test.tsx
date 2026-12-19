/**
 * The misses of a partially published post, on the card itself.
 *
 * A direct publish to three accounts that reached two of them archives the post
 * as if it were done. Until this strip the only trace was the global "N failed
 * publishes" button, so the card claimed a clean publish it never had.
 */
import { describe, expect, test, vi } from "vitest"

import { renderWithProviders, screen, userEvent } from "@/test/render"
import type { PublishFailureGroup, PublishTaskStatus } from "@/services/publish-tasks"

import { PostFailureGroupChips } from "./PostFailureGroupChips"
import { hintOf } from "@/test/support/hint"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"

const task = (o: Partial<PublishTaskStatus> = {}): PublishTaskStatus => ({
  task_id: "t1",
  status: "failed",
  platform: "x",
  platform_username: "bob",
  connection_id: "conn-b",
  publish_task_id: "pt1",
  error: "The platform rejected the post. Check the draft in Postory before retrying.",
  failure_code: "client_error",
  ...o,
})

const group = (tasks: PublishTaskStatus[]): PublishFailureGroup => ({
  post_id: "p1",
  post_status: "archived",
  tasks,
})

describe("the failure strip", () => {
  test("names every account the post never reached, with the reason in the title", () => {
    renderWithProviders(
      <PostFailureGroupChips
        group={group([
          task(),
          task({ task_id: "t2", platform_username: "carol", connection_id: "conn-c" }),
        ])}
      />,
    )
    const chip = screen.getByText("Didn’t reach @bob")
    // Worded from failure_code, never the server's error text.
    expect(hintOf(chip)).toBe("The platform rejected this post. Check its text and media, then retry.")
    expect(screen.getByText("Didn’t reach @carol")).toBeInTheDocument()
  })

  test("falls back to the platform when the handle is missing", () => {
    renderWithProviders(
      <PostFailureGroupChips group={group([task({ platform_username: undefined })])} />,
    )
    expect(screen.getByText("Didn’t reach X")).toBeInTheDocument()
  })

  test("Retry hands the whole group back, once", async () => {
    const onRetry = vi.fn().mockResolvedValue(undefined)
    const g = group([task()])
    renderWithProviders(<PostFailureGroupChips group={g} onRetry={onRetry} />)
    await userEvent.click(screen.getByRole("button", { name: "Retry" }))
    expect(onRetry).toHaveBeenCalledTimes(1)
    expect(onRetry).toHaveBeenCalledWith(g)
  })

  test("with no retry available it is still a statement, not a dead button", () => {
    renderWithProviders(<PostFailureGroupChips group={group([task()])} />)
    expect(screen.getByText("Didn’t reach @bob")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument()
  })

  test("a group whose tasks all succeeded renders nothing", () => {
    const { container } = renderWithProviders(
      <PostFailureGroupChips group={group([task({ status: "completed" })])} />,
    )
    expect(container).toBeEmptyDOMElement()
  })

  test("names a Facebook Page bare: its network has no handle prefix", () => {
    setNetworksCatalog(networksCatalog())
    renderWithProviders(
      <PostFailureGroupChips group={group([task({ platform: "facebook", platform_username: "t104_fb" })])} />,
    )
    expect(screen.getByText("Didn’t reach t104_fb")).toBeInTheDocument()
  })
})
