/**
 * "Split to fit" says it worked only once the post that came back reads within the
 * account's limit — a 200 over a stale part said "within 500" while the card still showed 639/500.
 */
import { fireEvent, screen, waitFor } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import { toast } from "sonner"
import { fitSessionPost } from "@/services/sessions"
import { makeThreadsConnector } from "@/test/factories/connectors"
import { renderWith } from "@/test/render/providers"
import type { SessionDetail, SessionPost } from "@/types/session"
import { SessionPostLimitNotice } from "./SessionPostLimitNotice"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/sessions", () => ({ fitSessionPost: vi.fn() }))

const threads = makeThreadsConnector({ id: "conn-threads", platform_username: "me_threads" })
const long = "word ".repeat(128).trim() // 639 characters
const post = { id: "p1", post: long, parts: null, perConnectionSettings: {} } as unknown as SessionPost

function renderNotice(onFitted?: (id: string) => void) {
  const onPostUpdate = vi.fn()
  renderWith(<SessionPostLimitNotice
    post={post} sessionId="s1" connector={threads} platform="threads" overLimitBy={139} overParts={[]}
    accountLimit={500} isGhost={false} disabled={false} beforeFit={async () => true} onPostUpdate={onPostUpdate} onFitted={onFitted}
  />, { referenceData: true })
  return onPostUpdate
}

beforeEach(() => vi.clearAllMocks())

it("reports a failure when the post that came back is still over the limit", async () => {
  vi.mocked(fitSessionPost).mockResolvedValue({ posts: [{ ...post, parts: ["old short part"] }] } as unknown as SessionDetail)
  renderNotice()
  fireEvent.click(screen.getByRole("button", { name: "Split to fit 500" }))
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't split the post. Shorten it and try again."))
  expect(toast.success).not.toHaveBeenCalled()
})

it("says how many parts it made once each is within the limit", async () => {
  const parts = ["word ".repeat(64).trim(), "word ".repeat(64).trim()]
  vi.mocked(fitSessionPost).mockResolvedValue({ posts: [{ ...post, parts }] } as unknown as SessionDetail)
  const onPostUpdate = renderNotice()
  fireEvent.click(screen.getByRole("button", { name: "Split to fit 500" }))
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith(expect.stringContaining("Split into 2 parts, each within 500")))
  expect(onPostUpdate).toHaveBeenCalledTimes(1)
})

it("reads an extra account's own split, never the shared text, and shows its tab", async () => {
  const parts = ["word ".repeat(64).trim(), "word ".repeat(64).trim()]
  vi.mocked(fitSessionPost).mockResolvedValue({
    posts: [{ ...post, perConnectionSettings: { "conn-threads": { target: true, partsOverride: parts } } }],
  } as unknown as SessionDetail)
  const onFitted = vi.fn()
  renderNotice(onFitted)
  fireEvent.click(screen.getByRole("button", { name: "Split to fit 500" }))
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith(expect.stringContaining("Split into 2 parts, each within 500")))
  expect(toast.error).not.toHaveBeenCalled()
  expect(onFitted).toHaveBeenCalledWith("conn-threads")
})
