import { act } from "@testing-library/react"
import { beforeEach, describe, expect, test, vi, type Mock } from "vitest"
import { toast } from "sonner"

import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render"
import { ApiError, markApiNetworkFailure } from "@/services/api"
import * as review from "@/services/postReview"
import * as share from "@/services/postShareLinks"
import { SharePreviewButton } from "@/components/share/SharePreviewButton"
import { ClientReviewButton } from "./ClientReviewButton"

vi.mock("@/services/postReview", () => ({
  getReviewRequest: vi.fn(), createReviewRequest: vi.fn(), revokeReviewRequest: vi.fn(),
}))
vi.mock("@/services/postShareLinks", () => ({
  getShareLink: vi.fn(), createShareLink: vi.fn(), revokeShareLink: vi.fn(),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

/** A request with no answer: never the browser's own words (`apiErrorText`). */
const UNREACHED = "Couldn't reach Postory. Check your connection and try again."

const approval: review.ReviewRequest = {
  status: "waiting", changed_since: false, comments: [],
  created_at: "2026-12-04T10:00:00Z", expires_at: "2026-12-18T10:00:00Z",
  url: "https://postory.io/r/test-link",
}
const preview: share.PostShareLink = {
  created_at: "2026-12-04T10:00:00Z", url: "https://postory.io/p/test-link",
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

function linkHandlers<T extends { url?: string | null }>({ name, render, get, create, revoke, value, trigger, createLabel, field, failed }: {
  name: string
  render: () => void
  get: Mock<(postId: string) => Promise<T | null>>
  create: Mock<(postId: string) => Promise<T>>
  revoke: Mock<(postId: string) => Promise<void>>
  value: T
  trigger: string
  createLabel: string
  field: string
  failed: string
}) {
  describe(`${name} event errors`, () => {
    beforeEach(() => {
      get.mockResolvedValue(null)
      create.mockImplementation(async () => value)
      revoke.mockResolvedValue(undefined)
    })

    test.each([
      ["API refusal", () => new ApiError(403, "You don't have access to this."), false],
      ["server timeout", () => new ApiError(504, "Gateway timeout"), false],
      ["reported network failure", () => {
        const error = new TypeError("Failed to fetch")
        markApiNetworkFailure(error)
        return error
      }, false],
      ["cancelled request", () => new DOMException("Request cancelled", "AbortError"), false],
      ["unexpected client bug", () => new TypeError("Invalid link state"), true],
    ] as const)("opening handles %s and can be reopened", async (_label, makeError, reported) => {
      const log = vi.spyOn(console, "error").mockImplementation(() => {})
      const read = deferred<T | null>()
      get.mockReturnValueOnce(read.promise)
      const error = makeError()
      const user = userEvent.setup()
      render()

      await user.click(screen.getByRole("button", { name: trigger }))
      expect(screen.getByRole("status")).toBeInTheDocument()
      // Reject the actual promise awaited by the event callback. Vitest also
      // fails this test on a global unhandled rejection, even after the toast.
      await act(async () => { read.reject(error) })

      expect(toast.error).toHaveBeenCalledWith(failed, {
        description: error instanceof ApiError ? error.detail : error instanceof TypeError ? UNREACHED : error instanceof Error ? error.message : undefined,
      })
      await waitFor(() => expect(screen.queryByRole("status")).not.toBeInTheDocument())
      expect(screen.queryByRole("button", { name: createLabel })).not.toBeInTheDocument()
      expect(log).toHaveBeenCalledTimes(reported ? 1 : 0)
      if (reported) expect(log).toHaveBeenCalledWith(expect.any(String), error)

      await user.click(screen.getByRole("button", { name: trigger }))
      expect(await screen.findByRole("button", { name: createLabel })).toBeEnabled()
      expect(get).toHaveBeenCalledTimes(2)
    })

    test("a rejected create keeps its message, releases busy and retries successfully", async () => {
      const log = vi.spyOn(console, "error").mockImplementation(() => {})
      const pending = deferred<T>()
      create.mockReturnValueOnce(pending.promise)
      const user = userEvent.setup()
      render()
      await user.click(screen.getByRole("button", { name: trigger }))
      const button = await screen.findByRole("button", { name: createLabel })
      await user.click(button)
      expect(button).toBeDisabled()

      await act(async () => { pending.reject(new ApiError(409, "The post changed. Refresh and try again.")) })

      expect(toast.error).toHaveBeenCalledWith(failed, { description: "The post changed. Refresh and try again." })
      expect(log).not.toHaveBeenCalled()
      expect(button).toBeEnabled()
      await user.click(button)
      expect(await screen.findByRole("textbox", { name: field })).toHaveValue(value.url)
      expect(create).toHaveBeenCalledTimes(2)
    })

    test("an unexpected revoke error reports once, releases busy and retries successfully", async () => {
      const log = vi.spyOn(console, "error").mockImplementation(() => {})
      const pending = deferred<void>()
      get.mockImplementationOnce(async () => value)
      revoke.mockReturnValueOnce(pending.promise)
      const error = new TypeError("Invalid revoke response")
      const user = userEvent.setup()
      render()
      await user.click(screen.getByRole("button", { name: trigger }))
      const button = await screen.findByRole("button", { name: "Revoke link" })
      await user.click(button)
      expect(button).toBeDisabled()

      await act(async () => { pending.reject(error) })

      expect(toast.error).toHaveBeenCalledWith(failed, { description: UNREACHED })
      expect(log).toHaveBeenCalledTimes(1)
      expect(log).toHaveBeenCalledWith(expect.any(String), error)
      expect(button).toBeEnabled()
      expect(screen.getByRole("textbox", { name: field })).toBeInTheDocument()
      await user.click(button)
      expect(await screen.findByRole("button", { name: createLabel })).toBeEnabled()
      expect(screen.queryByRole("textbox", { name: field })).not.toBeInTheDocument()
      expect(revoke).toHaveBeenCalledTimes(2)
      expect(toast.success).toHaveBeenCalledWith("Link revoked. It no longer opens.")
    })
  })
}

linkHandlers({
  name: "Approval link", render: () => { renderWithProviders(<ClientReviewButton postId="post-1" />) },
  get: vi.mocked(review.getReviewRequest), create: vi.mocked(review.createReviewRequest), revoke: vi.mocked(review.revokeReviewRequest),
  value: approval, trigger: "Request approval", createLabel: "Create approval link", field: "Approval link",
  failed: "Couldn't update the approval link",
})
linkHandlers({
  name: "Preview link", render: () => { renderWithProviders(<SharePreviewButton postId="post-1" />) },
  get: vi.mocked(share.getShareLink), create: vi.mocked(share.createShareLink), revoke: vi.mocked(share.revokeShareLink),
  value: preview, trigger: "Share preview", createLabel: "Create link", field: "Preview link",
  failed: "Couldn't update the preview link",
})

test("an existing approval can be replaced and updates its host and link", async () => {
  const next = { ...approval, url: "https://postory.io/r/replacement" }
  vi.mocked(review.getReviewRequest).mockResolvedValue(approval)
  vi.mocked(review.createReviewRequest).mockResolvedValue(next)
  const onChange = vi.fn()
  const user = userEvent.setup()
  renderWithProviders(<ClientReviewButton postId="post-1" summary={{ status: "waiting", changed_since: false }} onChange={onChange} />)

  await user.click(screen.getByRole("button", { name: "Waiting for approval" }))
  await user.click(await screen.findByRole("button", { name: "Send new request" }))

  expect(screen.getByRole("textbox", { name: "Approval link" })).toHaveValue(next.url)
  expect(onChange).toHaveBeenLastCalledWith({ status: "waiting", changed_since: false, decided_at: null })
  expect(toast.success).toHaveBeenCalledWith("New link ready. The old one no longer opens.")
})
