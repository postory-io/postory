/**
 * The posts list's card has Fix & format among its quick buttons (
 * the chat card's action model): one click runs the assistant's
 * own Fix & format and saves the fixed copy to the post with the version the
 * card read. Off while it runs, on an empty post and on a thread.
 */
import { beforeEach, describe, expect, test, vi } from "vitest"

import { makePost, makeXConnector } from "@/test/factories"
import { renderWithProviders, screen, waitFor } from "@/test/render"
import { userEvent } from "@testing-library/user-event"
import { PostCard } from "@/components/post/PostCard"
import { assistantEdit } from "@/services/assistant"
import { updatePost } from "@/services/posts"
import type { Post } from "@/types/post"

import { listCardVocabulary } from "./listCardVocabulary"

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: { id: "u1", name: "Tester", avatar_url: null }, refreshUser: vi.fn(async () => undefined) }),
}))
vi.mock("@/hooks/useReferenceData", () => ({ useReferenceData: () => ({ data: undefined }) }))
vi.mock("@/services/assistant", () => ({ assistantEdit: vi.fn() }))
vi.mock("@/services/posts", () => ({
  getPost: vi.fn(),
  updatePost: vi.fn(),
  updatePostStatus: vi.fn(),
  unschedulePost: vi.fn(),
  deletePost: vi.fn(),
}))
vi.mock("@/services/scheduled-posts", () => ({
  cancelScheduledPost: vi.fn(),
  updateScheduledPost: vi.fn(),
  deleteScheduledPost: vi.fn(),
}))

const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
const connectors = [alice]

function Card({ post }: { post: Post }) {
  return (
    <PostCard post={post} currentStatus="draft" onPostChange={() => {}}
      connectors={connectors} vocabulary={listCardVocabulary(post, undefined, connectors, "draft")} />
  )
}

beforeEach(() => vi.clearAllMocks())

describe("the list card's Fix & format", () => {
  test("sends the assistant's fix-format and saves the fixed copy with the card's version", async () => {
    const post = makePost({ id: "p1", status: "draft", content: "teh copy", editVersion: "v1" })
    vi.mocked(assistantEdit).mockResolvedValue({ reply: "", new_post_text: "The copy." })
    vi.mocked(updatePost).mockResolvedValue({ ...post, content: "The copy.", editVersion: "v2" })
    renderWithProviders(<Card post={post} />)

    const button = screen.getByRole("button", { name: "Fix & Format" })
    // Its slot in the model's order: Recreate · Format · Copy.
    const order = [...screen.getByTestId("post-card-quick-bar").querySelectorAll("[data-quick]")].map((el) => el.getAttribute("data-quick"))
    expect(order.slice(order.indexOf("recreate"), order.indexOf("copy") + 1)).toEqual(["recreate", "format", "copy"])

    await userEvent.click(button)
    await waitFor(() => expect(updatePost).toHaveBeenCalled())
    expect(assistantEdit).toHaveBeenCalledWith(expect.objectContaining({
      post_text: "teh copy", quick_action: "fix-format", caller: "drafts_card",
    }))
    expect(vi.mocked(updatePost).mock.calls[0]).toEqual(["p1", expect.objectContaining({ expectEditVersion: "v1" })])
    expect(JSON.stringify(vi.mocked(updatePost).mock.calls[0][1])).toContain("The copy.")
  })

  test("is off while it runs", async () => {
    const post = makePost({ id: "p1", status: "draft", content: "teh copy" })
    vi.mocked(assistantEdit).mockReturnValue(new Promise(() => {}))
    renderWithProviders(<Card post={post} />)
    await userEvent.click(screen.getByRole("button", { name: "Fix & Format" }))
    await waitFor(() => expect(screen.getByRole("button", { name: "Fix & Format" })).toBeDisabled())
    expect(assistantEdit).toHaveBeenCalledTimes(1)
  })

  test("is off on a post with no text", () => {
    renderWithProviders(<Card post={makePost({ id: "p1", status: "draft", content: "" })} />)
    expect(screen.getByRole("button", { name: "Fix & Format" })).toBeDisabled()
    expect(assistantEdit).not.toHaveBeenCalled()
  })

  test("is off on a thread: its parts are the composer's to format", () => {
    const post = makePost({
      id: "p1", status: "draft", content: "one", isThread: true,
      segments: [{ id: "s2", content: "two", media: [] }],
    })
    renderWithProviders(<Card post={post} />)
    expect(screen.getByRole("button", { name: "Fix & Format" })).toBeDisabled()
  })
})
