/** A saved post in the composer: a pasted link becomes its tile, at most five, × takes it off; Open in chat's arrival. */
import { beforeEach, describe, expect, it, vi } from "vitest"
import { useState } from "react"
vi.mock("@/services/attachedPosts", () => ({ resolvePostLink: vi.fn() }))

import { ApiError } from "@/services/apiError"
import { resolvePostLink } from "@/services/attachedPosts"
import { handOffPost } from "@/lib/openPostInChat"
import { act, fireEvent, renderWithProviders as render, screen, within } from "@/test/render"
import type { AttachedPost } from "@/types/attachedPost"
import { AttachedPostStrip } from "./AttachedPostTile"
import { MessagePosts } from "./MessagePosts"
import { useAttachedPosts } from "./useAttachedPosts"
import { usePastedPostLink } from "./usePastedPostLink"
import { askOver, usePostHandoff } from "./usePostHandoff"

const post = (id: string, over: Partial<AttachedPost> = {}): AttachedPost =>
  ({ id, status: "draft", text: `Post ${id}`, media_url: null, media_type: null, attachable: true, ...over })
const link = (id: string) => `${window.location.origin}/calendar?focus=${id}`

function Box({ target = null }: { target?: string | null }) {
  const [message, setMessage] = useState("")
  const posts = useAttachedPosts(true)
  const onPasted = usePastedPostLink(posts, message, setMessage, "chat")
  usePostHandoff(target, posts, (ask) => setMessage((typed) => askOver(ask, typed)))
  return (
    <>
      <textarea aria-label="box" value={message} onChange={(e) => { setMessage(e.target.value); onPasted(e.target.value) }} />
      <AttachedPostStrip posts={posts} />
    </>
  )
}
const paste = (text: string) => act(async () => { fireEvent.change(screen.getByLabelText("box"), { target: { value: text } }) })
const tiles = () => screen.queryAllByTestId("chat-attached-post")

beforeEach(() => { vi.clearAllMocks(); sessionStorage.clear() })

describe("a pasted link", () => {
  it("becomes the post's tile and leaves the text; × takes it off", async () => {
    vi.mocked(resolvePostLink).mockResolvedValue(post("p1"))
    render(<Box />)
    await paste(link("p1"))
    expect(tiles()).toHaveLength(1)
    expect(within(tiles()[0]).getByTestId("chat-attached-post-badge")).toBeInTheDocument()
    expect(screen.getByLabelText("box")).toHaveValue("")
    fireEvent.click(screen.getByRole("button", { name: "Remove post" }))
    expect(tiles()).toHaveLength(0)
  })

  it.each([
    ["a published post", () => vi.mocked(resolvePostLink).mockResolvedValue(post("p1", { attachable: false, status: "archived" }))],
    ["no post of theirs", () => vi.mocked(resolvePostLink).mockRejectedValue(new ApiError(404, "no"))],
  ])("%s stays a link", async (_, arrange) => {
    arrange()
    render(<Box />)
    await paste(link("p1"))
    expect(tiles()).toHaveLength(0)
    expect(screen.getByLabelText("box")).toHaveValue(link("p1"))
  })

  it("another site's link is never asked about", async () => {
    render(<Box />)
    await paste("https://example.com/calendar?focus=p1")
    expect(resolvePostLink).not.toHaveBeenCalled()
  })

  it("takes five posts, the sixth is refused with the reason", async () => {
    render(<Box />)
    for (const id of ["1", "2", "3", "4", "5", "6"]) {
      vi.mocked(resolvePostLink).mockResolvedValue(post(id))
      await paste(link(id))
    }
    expect(tiles()).toHaveLength(5)
    expect(screen.getByRole("alert")).toHaveTextContent("At most 5 posts per message.")
  })
})

it("Open in chat's post and ask arrive in the box on screen", async () => {
  render(<Box target="home" />)
  await act(async () => { handOffPost("home", { post: post("p1"), ask: "draw an image" }) })
  expect(tiles()).toHaveLength(1)
  expect(screen.getByLabelText("box")).toHaveValue("draw an image")
})

it("a sent message shows the same tile, a link to the post with no board", () => {
  render(<MessagePosts posts={[{ id: "p1", text: "Hello", media_url: "https://cdn.test/a.png", media_type: "image", board_post_id: null }]} />)
  expect(within(screen.getByTestId("message-posts")).getByRole("link")).toHaveAttribute("href", expect.stringContaining("focus=p1"))
})
