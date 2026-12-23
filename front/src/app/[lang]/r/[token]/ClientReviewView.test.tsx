import { afterEach, describe, expect, it, vi } from "vitest"
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render"
import type { PublicReview } from "@/services/publicReview"
import { ClientReviewView } from "./ClientReviewView"

const review: PublicReview = {
  status: "waiting",
  decided_at: null,
  expires_at: "2026-12-11T10:00:00Z",
  comments: [],
  accounts: [
    {
      key: "a1",
      platform: "x",
      handle: "kiln_x",
      display_name: "Kiln",
      handle_prefix: "@",
      avatar_url: null,
      verified_type: null,
      parts: [{ kind: "thread", text: "Spring drop on X", media: [{ available: false, url: null, media_type: "image", mime_type: "image/jpeg" }] }],
    },
    {
      key: "a2",
      platform: "linkedin",
      handle: "Kiln Studio",
      display_name: "Kiln Studio",
      handle_prefix: "",
      avatar_url: null,
      verified_type: null,
      parts: [{ kind: "thread", text: "Spring drop on LinkedIn", media: [] }],
    },
  ],
}

function answer(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }))
}

afterEach(() => vi.unstubAllGlobals())

describe("ClientReviewView", () => {
  it("shows each account's version and says a deleted file is gone", async () => {
    renderWithProviders(<ClientReviewView token="tok" initial={review} />)
    expect(screen.getByText("Spring drop on X")).toBeInTheDocument()
    expect(screen.getByTestId("client-review-media-missing")).toHaveTextContent("A media file is no longer available")
    await userEvent.click(screen.getByRole("tab", { name: /Kiln Studio/ }))
    expect(screen.getByText("Spring drop on LinkedIn")).toBeInTheDocument()
  })

  it("posts a comment without credentials and renders the answer as plain text", async () => {
    const fetchMock = vi.fn(() => answer(200, {
      ...review,
      comments: [{ account_key: null, author_name: "Ann", body: "<script>alert(1)</script>", created_at: "2026-11-27T10:00:00Z" }],
    }))
    vi.stubGlobal("fetch", fetchMock)
    renderWithProviders(<ClientReviewView token="tok" initial={review} />)
    await userEvent.type(screen.getByTestId("client-review-comment-box"), "Shorter please")
    await userEvent.type(screen.getByTestId("client-review-name"), "Ann")
    await userEvent.click(screen.getByRole("button", { name: "Send" }))
    await waitFor(() => expect(screen.getByTestId("client-review-comment")).toBeInTheDocument())
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toContain("/api/public/review/tok/comments")
    expect(init.credentials).toBe("omit")
    expect(JSON.parse(init.body as string)).toEqual({ body: "Shorter please", author_name: "Ann", account_key: null })
    expect(screen.getByTestId("client-review-comment")).toHaveTextContent("<script>alert(1)</script>")
    expect(document.querySelector("[data-testid=client-review-comment] script")).toBeNull()
  })

  it("counts an over-long comment inline and will not send it", async () => {
    renderWithProviders(<ClientReviewView token="tok" initial={review} />)
    const box = screen.getByTestId("client-review-comment-box")
    await userEvent.click(box)
    await userEvent.paste("x".repeat(2001))
    expect(screen.getByText("2,001 / 2,000")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled()
  })

  it("says too many messages on a 429", async () => {
    vi.stubGlobal("fetch", vi.fn(() => answer(429, { detail: "Rate limit exceeded" })))
    renderWithProviders(<ClientReviewView token="tok" initial={review} />)
    await userEvent.type(screen.getByTestId("client-review-comment-box"), "Hi")
    await userEvent.click(screen.getByRole("button", { name: "Send" }))
    expect(await screen.findByText("Too many messages, try again in a minute")).toBeInTheDocument()
  })

  it("approves, and a link gone meanwhile turns the page inactive", async () => {
    const fetchMock = vi.fn()
      .mockImplementationOnce(() => answer(200, { ...review, status: "approved", decided_at: "2026-11-27T10:00:00Z" }))
      .mockImplementationOnce(() => answer(404, { detail: "Not found" }))
    vi.stubGlobal("fetch", fetchMock)
    renderWithProviders(<ClientReviewView token="tok" initial={review} />)
    await userEvent.click(screen.getByTestId("client-review-approve"))
    await waitFor(() => expect(screen.getByTestId("client-review-approve")).toHaveAttribute("aria-pressed", "true"))
    expect(screen.getByTestId("client-review-decision")).toHaveTextContent("You approved this")
    await userEvent.click(screen.getByTestId("client-review-request-changes"))
    expect(await screen.findByText("This review link is no longer active")).toBeInTheDocument()
  })
})
