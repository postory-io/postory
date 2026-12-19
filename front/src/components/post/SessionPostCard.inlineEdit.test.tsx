import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { toast } from "sonner"
import { ApiError } from "@/services/api"
import { updateSessionPost } from "@/services/sessions"
import { renderWith } from "@/test/render/providers"
import { makeThreadsConnector } from "@/test/factories/connectors"
import type { SessionPost } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/sessions", () => ({ updateSessionPost: vi.fn() }))
// Edit & Schedule opens on the card's saved draft (saved first).
vi.mock("@/services/posts", async (importOriginal) => {
  const { makePost } = await import("@/test/factories/posts")
  return {
    ...await importOriginal<typeof import("@/services/posts")>(),
    createPostFromSession: vi.fn(async () => ({ post: makePost({ id: "saved-draft" }), session: {} })),
    getPost: vi.fn(async () => makePost({ id: "saved-draft" })),
  }
})
vi.mock("@/services/scheduled-posts", () => ({
  listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })),
  // The composer reads its post's rows itself (useComposerPlanRows).
  listPostRows: vi.fn(async () => []),
}))

const post = {
  id: "post-one", post: "Saved copy", parts: null, isThread: false,
  model: null, dbPostId: null, perConnectionSettings: {},
} as SessionPost

beforeEach(() => {
  vi.clearAllMocks()
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(globalThis as { CSS?: unknown }).CSS = css
})

describe("Studio inline post edit", () => {
  it.each([409, 503])("keeps typed text after a retryable %s save failure", async (status) => {
    vi.mocked(updateSessionPost).mockRejectedValue(new ApiError(status, "retry later"))
    renderWith(<SessionPostCard post={post} sessionId="studio-session" />, {
      auth: true, referenceData: true,
    })
    const body = screen.getByTestId("session-post-body") as HTMLTextAreaElement
    fireEvent.change(body, { target: { value: "Unsaved revision" } })
    fireEvent.blur(body)

    await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(1))
    expect(body).toHaveValue("Unsaved revision")
  })

  it.each([new ApiError(500, "temporary failure"), new TypeError("Network unavailable")])(
    "keeps the pending copy and retries after a %s failure", async (failure) => {
    vi.mocked(updateSessionPost).mockRejectedValueOnce(failure).mockResolvedValueOnce({} as never)
    renderWith(<SessionPostCard post={post} sessionId="studio-session" />, {
      auth: true, referenceData: true,
    })
    const body = screen.getByTestId("session-post-body") as HTMLTextAreaElement
    fireEvent.change(body, { target: { value: "Pending revision" } })
    fireEvent.blur(body)

    await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(1))
    expect(body).toHaveValue("Pending revision")
    fireEvent.blur(body)
    await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(2))
    expect(body).toHaveValue("Pending revision")
  })

  it("shows an over-limit cue and routes direct Post to the editor", () => {
    const connector = makeThreadsConnector({ platform_username: "writer" })
    const onPostToSocial = vi.fn()
    renderWith(<SessionPostCard
      post={{ ...post, post: "a".repeat(532), socialConnectionId: connector.id }}
      sessionId="studio-session" connectors={[connector]} boundConnectionId={connector.id}
      onPostToSocial={onPostToSocial} onRegenerate={vi.fn()}
    />, { auth: true, referenceData: true })

    expect(screen.getByRole("status")).toHaveTextContent("Trim 32 characters")
    fireEvent.click(screen.getByRole("button", { name: "Post to @writer" }))
    expect(onPostToSocial).not.toHaveBeenCalled()
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
  })

  it("shows the intended platform cap without a connected account", () => {
    renderWith(<SessionPostCard
      post={{ ...post, post: "a".repeat(532), contentPlatform: "threads" }}
      sessionId="studio-session" connectors={[]}
    />, { auth: true, referenceData: true })

    expect(screen.getByRole("status")).toHaveTextContent("Trim 32 characters")
  })

  it("routes a hidden account thread version to the editor before direct Post", async () => {
    const connector = makeThreadsConnector({ platform_username: "writer" })
    const onPostToSocial = vi.fn()
    renderWith(<SessionPostCard
      post={{ ...post, socialConnectionId: connector.id,
        perConnectionSettings: { [connector.id]: { partsOverride: ["Hidden first", "Hidden second"] } } }}
      sessionId="studio-session" connectors={[connector]} boundConnectionId={connector.id}
      onPostToSocial={onPostToSocial} onRegenerate={vi.fn()}
    />, { auth: true, referenceData: true })

    fireEvent.click(screen.getByRole("button", { name: "Post to @writer" }))
    await screen.findByRole("dialog", { name: "Edit Post" })
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
    expect(onPostToSocial).not.toHaveBeenCalled()
  })

  it("coalesces two blurs after an in-flight save into one latest revision", async () => {
    let releaseFirst!: (session: never) => void
    vi.mocked(updateSessionPost)
      .mockImplementationOnce(() => new Promise((resolve) => { releaseFirst = resolve }))
      .mockResolvedValue({} as never)
    renderWith(<SessionPostCard post={post} sessionId="studio-session" />, {
      auth: true, referenceData: true,
    })
    const body = screen.getByTestId("session-post-body") as HTMLTextAreaElement
    fireEvent.change(body, { target: { value: "A" } })
    fireEvent.blur(body)
    await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(1))
    fireEvent.change(body, { target: { value: "AB" } })
    fireEvent.blur(body)
    fireEvent.blur(body)
    releaseFirst({} as never)
    await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(2))
    expect(vi.mocked(updateSessionPost).mock.calls[1][2]).toEqual({ post: "AB" })
  })

  it("does not publish an unsaved inline revision and retries it before confirmation", async () => {
    const connector = makeThreadsConnector({ platform_username: "writer" })
    const onPostToSocial = vi.fn(async () => {})
    vi.mocked(updateSessionPost)
      .mockRejectedValueOnce(new ApiError(500, "temporary failure"))
      .mockRejectedValueOnce(new ApiError(500, "temporary failure"))
      .mockResolvedValueOnce({} as never)
    renderWith(<SessionPostCard
      post={{ ...post, socialConnectionId: connector.id }}
      sessionId="studio-session" connectors={[connector]} boundConnectionId={connector.id}
      onPostToSocial={onPostToSocial} onRegenerate={vi.fn()}
    />, { auth: true, referenceData: true })

    // One account: the card reads as the Threads post until a click opens the editor.
    fireEvent.click(screen.getByTestId("network-post-card"))
    const body = screen.getByTestId("session-post-body") as HTMLTextAreaElement
    fireEvent.change(body, { target: { value: "Unsaved revision" } })
    fireEvent.blur(body)
    await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByRole("button", { name: "Post to @writer" }))
    await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(2))
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
    expect(onPostToSocial).not.toHaveBeenCalled()
    expect(body).toHaveValue("Unsaved revision")

    fireEvent.click(screen.getByRole("button", { name: "Post to @writer" }))
    await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(3))
    const confirm = await screen.findByRole("alertdialog")
    fireEvent.click(screen.getByRole("button", { name: "Post" }))
    await waitFor(() => expect(onPostToSocial).toHaveBeenCalledWith(connector.id, {
      text: "Unsaved revision", parts: null,
    }))
    expect(confirm).not.toBeInTheDocument()
  })

  it("refuses direct Post while a pending thread contains an empty part", async () => {
    const connector = makeThreadsConnector({ platform_username: "writer" })
    const onPostToSocial = vi.fn(async () => {})
    renderWith(<SessionPostCard
      post={{ ...post, post: "First part", parts: ["First part", "Second part"], isThread: true,
        socialConnectionId: connector.id }}
      sessionId="studio-session" connectors={[connector]} boundConnectionId={connector.id}
      onPostToSocial={onPostToSocial} onRegenerate={vi.fn()}
    />, { auth: true, referenceData: true })

    fireEvent.click(screen.getByText("Second part"))
    const second = await screen.findByPlaceholderText("Add part 2...")
    fireEvent.change(second, { target: { value: "Revised second part" } })
    fireEvent.click(screen.getByTestId("post-card-add-part"))
    await screen.findByPlaceholderText("Add part 3...")
    fireEvent.click(screen.getByRole("button", { name: "Post to @writer" }))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
      "Fill in or remove the empty post in the thread.",
    ))
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
    expect(onPostToSocial).not.toHaveBeenCalled()
    expect(updateSessionPost).not.toHaveBeenCalled()
  })

})
