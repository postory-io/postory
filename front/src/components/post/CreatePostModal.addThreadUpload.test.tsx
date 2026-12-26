/**
 * Add to thread builds part 1 from the single post's files as
 * they are: one still uploading would land on no part (hidden, yet saved with
 * the post). So Add to thread waits for it, and Save never runs before it lands.
 * A part removed with its file still on the way holds the
 * delivery back until that file is off the post.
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
  deleteMedia: vi.fn(async () => {}),
}))

import { toast } from "sonner"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { makeXConnector } from "@/test/factories/connectors"
import { makePost, makePostSegment } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { act, screen, userEvent, waitFor, within } from "@/test/render"
import { deleteMedia, type PostMediaResponse } from "@/services/media"

const x = makeXConnector({ id: "x-1", platform_username: "alice" })
const landed: PostMediaResponse = {
  id: "m-new", public_url: "https://cdn.test/m-new.png", media_type: "image", mime_type: "image/png",
  file_size: 1000, file_name: "a.png", status: "uploaded", position: 0,
  uploaded_at: "2026-11-25T00:00:00Z", expires_at: null,
}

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

  await act(async () => landUpload(landed))
  await waitFor(() => expect(add).toBeEnabled())

  await user.click(add)
  const parts = await screen.findAllByTestId("thread-part")
  expect(within(parts[0]).getByRole("img")).toHaveAttribute("src", expect.stringContaining("m-new"))
})

it("Publish now waits for a removed part's file: still being confirmed, then being deleted", async () => {
  let deleted: () => void = () => {}
  vi.mocked(deleteMedia).mockImplementationOnce(() => new Promise<void>((resolve) => { deleted = resolve }))
  const user = userEvent.setup({ delay: null })
  renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()}
      initialPost={makePost({
        id: "post-1", content: "one", socialConnectionId: x.id, isThread: true,
        segments: [makePostSegment({ content: "two" })],
      })}
      initialScheduledPosts={[]}
    />,
    { auth: true, referenceData: true },
  )
  await act(async () => {})
  /** Publish now… as the user presses it: its confirm opens, or it says the upload is waited for. */
  const publish = async () => {
    vi.mocked(toast.info).mockClear()
    await user.click(screen.getByRole("button", { name: "More ways to send" }))
    await user.click(await screen.findByRole("menuitem", { name: "Publish now…" }))
    if (vi.mocked(toast.info).mock.calls.length > 0) {
      expect(toast.info).toHaveBeenCalledExactlyOnceWith("Wait for media uploads to finish.")
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
      return "waits"
    }
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Not now" }))
    return "opens"
  }

  const second = screen.getAllByTestId("thread-part")[1]
  await user.upload(within(second).getByTestId("media-file-input"), new File([new Uint8Array(1000)], "a.png", { type: "image/png" }))
  await user.click(within(second).getByTestId("part-remove"))
  await user.click(await screen.findByTestId("part-remove-confirm-button"))
  await waitFor(() => expect(screen.queryAllByTestId("thread-part")).toHaveLength(0))
  expect(screen.getByRole("button", { name: "Schedule" })).toBeDisabled()
  expect(await publish()).toBe("waits")

  await act(async () => landUpload(landed))
  expect(vi.mocked(deleteMedia).mock.calls).toEqual([["post-1", "m-new"]])
  expect(await publish()).toBe("waits")
  await act(async () => deleted())
  expect(await publish()).toBe("opens")
})
