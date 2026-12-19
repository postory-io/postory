import { fireEvent, screen, waitFor } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import userEvent from "@testing-library/user-event"
import { createPostFromSession, getPost } from "@/services/posts"
import { makeThreadsConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import type { SessionPost } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  createPostFromSession: vi.fn(),
  getPost: vi.fn(),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/components/post/CreatePostModal", () => ({
  CreatePostModal: ({ filterConnectionId, initialActiveConnectionId }: {
    filterConnectionId: string | null
    initialActiveConnectionId?: string
  }) => <div data-testid="schedule-target" data-filter={filterConnectionId ?? "none"} data-initial={initialActiveConnectionId ?? "none"} />,
}))

beforeEach(() => {
  vi.clearAllMocks()
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(globalThis as { CSS?: unknown }).CSS = css
})

it("does not carry a failed publish-review account into ordinary Edit & Schedule", async () => {
  const user = userEvent.setup()
  const reviewAccount = makeThreadsConnector({ id: "review-account", platform_username: "review" })
  const post = {
    id: "session-post", post: "Saved copy", parts: null, isThread: false,
    model: null, dbPostId: null, socialConnectionId: null,
    perConnectionSettings: { [reviewAccount.id]: { partsOverride: ["first", "second"] } },
  } as SessionPost
  vi.mocked(createPostFromSession)
    .mockRejectedValueOnce(new Error("temporary save failure"))
    .mockResolvedValueOnce({ post: makePost({ id: "saved-draft" }), session: {} } as never)
  vi.mocked(getPost).mockResolvedValue(makePost({ id: "shadow-post" }))

  renderWith(<SessionPostCard
    post={post} sessionId="studio-session" connectors={[reviewAccount]}
    onPostToSocial={vi.fn(async () => {})} onRegenerate={vi.fn()}
  />, { auth: true, referenceData: true })

  await user.click(screen.getByRole("button", { name: "More posting options" }))
  await user.click(await screen.findByRole("menuitem", { name: "Post to @review" }))
  await waitFor(() => expect(createPostFromSession).toHaveBeenCalledTimes(1))
  expect(screen.queryByTestId("schedule-target")).not.toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: "Edit & Schedule" }))
  const modal = await screen.findByTestId("schedule-target")
  expect(modal).toHaveAttribute("data-filter", "none")
  expect(modal).toHaveAttribute("data-initial", "none")
})

it("keeps the review account while the draft is saving and ignores a normal overlap", async () => {
  const user = userEvent.setup()
  const reviewAccount = makeThreadsConnector({ id: "review-account", platform_username: "review" })
  const post = {
    id: "session-post", post: "Saved copy", parts: null, isThread: false,
    model: null, dbPostId: null, socialConnectionId: null,
    perConnectionSettings: { [reviewAccount.id]: { partsOverride: ["first", "second"] } },
  } as SessionPost
  let resolveShadow!: (value: unknown) => void
  vi.mocked(createPostFromSession).mockReturnValue(new Promise((resolve) => { resolveShadow = resolve }) as never)
  vi.mocked(getPost).mockResolvedValue(makePost({ id: "shadow-post" }))

  renderWith(<SessionPostCard
    post={post} sessionId="studio-session" connectors={[reviewAccount]}
    onPostToSocial={vi.fn(async () => {})} onRegenerate={vi.fn()}
  />, { auth: true, referenceData: true })

  await user.click(screen.getByRole("button", { name: "More posting options" }))
  await user.click(await screen.findByRole("menuitem", { name: "Post to @review" }))
  await waitFor(() => expect(createPostFromSession).toHaveBeenCalledTimes(1))
  const normalOpen = screen.getByRole("button", { name: "Edit & Schedule" })
  expect(normalOpen).toBeDisabled()
  fireEvent.click(normalOpen)
  expect(createPostFromSession).toHaveBeenCalledTimes(1)

  resolveShadow({ post: makePost({ id: "saved-draft" }), session: {} })
  const modal = await screen.findByTestId("schedule-target")
  expect(modal).toHaveAttribute("data-filter", reviewAccount.id)
  expect(modal).toHaveAttribute("data-initial", reviewAccount.id)
  expect(createPostFromSession).toHaveBeenCalledTimes(1)
})
