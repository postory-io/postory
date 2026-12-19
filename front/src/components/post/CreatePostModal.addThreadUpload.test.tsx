/**
 * Add to thread builds part 1 from the single post's files as
 * they are: one still uploading would land on no part (hidden, yet saved with
 * the post). So Add to thread waits for it, and Save never runs before it lands.
 */
import { vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
let landUpload: (media: PostMediaResponse) => void = () => {}
vi.mock("@/services/media", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/media")>()),
  // An upload held until the test lands it.
  uploadFile: vi.fn(() => new Promise<PostMediaResponse>((resolve) => { landUpload = resolve })),
  getPostMedia: vi.fn(async () => []),
}))

import { CreatePostModal } from "@/components/post/CreatePostModal"
import { makeXConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { act, screen, userEvent, waitFor, within } from "@/test/render"
import type { PostMediaResponse } from "@/services/media"

const x = makeXConnector({ id: "x-1", platform_username: "alice" })

it("Add to thread waits for a running upload, then part 1 carries the file", async () => {
  const user = userEvent.setup({ delay: null })
  renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null}
      onPostCreated={vi.fn()} initialPost={makePost({ id: "post-1", content: "hello", socialConnectionId: x.id })}
      initialScheduledPosts={[]}
    />,
    { auth: true, referenceData: true },
  )
  await act(async () => {})

  await user.upload(screen.getByTestId("media-file-input"), new File([new Uint8Array(1000)], "a.png", { type: "image/png" }))
  const add = screen.getByTestId("composer-add-part")
  await waitFor(() => expect(add).toBeDisabled())
  expect(screen.getByRole("button", { name: "Save draft" })).toBeDisabled()

  await act(async () => landUpload({
    id: "m-new", public_url: "https://cdn.test/m-new.png", media_type: "image", mime_type: "image/png",
    file_size: 1000, file_name: "a.png", status: "uploaded", position: 0,
    uploaded_at: "2026-11-25T00:00:00Z", expires_at: null,
  }))
  await waitFor(() => expect(add).toBeEnabled())

  await user.click(add)
  const parts = await screen.findAllByTestId("thread-part")
  expect(within(parts[0]).getByRole("img")).toHaveAttribute("src", expect.stringContaining("m-new"))
})
