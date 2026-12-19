/**
 * The assistant's parts rewrite (Make a thread with AI) rebuilds
 * the parts from the files they hold now: one still uploading would land on no
 * part, hidden yet saved with the post. So no parts write runs while an upload
 * does — refused before the call; no file can start during it (every media
 * control is disabled while the assistant works); and an answer that still meets
 * one (the last guard) is dropped.
 */
import { http, HttpResponse } from "msw"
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

import { toast } from "sonner"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { makeXConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWith } from "@/test/render/providers"
import { act, screen, userEvent, waitFor, within } from "@/test/render"
import type { PostMediaResponse } from "@/services/media"

const x = makeXConnector({ id: "x-1", platform_username: "alice" })
const WAIT = "Wait for media uploads to finish."
const landed: PostMediaResponse = {
  id: "m-new", public_url: "https://cdn.test/m-new.png", media_type: "image", mime_type: "image/png",
  file_size: 1000, file_name: "a.png", status: "uploaded", position: 0,
  uploaded_at: "2026-11-25T00:00:00Z", expires_at: null,
}
const threadAnswer = {
  reply: "Split it.", new_post_text: null, new_parts: ["One.", "Two.", "Three."], part_limit: null, parts_over_limit: [],
}

function open() {
  renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null}
      onPostCreated={vi.fn()} initialPost={makePost({ id: "post-1", content: "One. Two. Three.", socialConnectionId: x.id })}
      initialScheduledPosts={[]}
    />,
    { auth: true, referenceData: true },
  )
}
const upload = (user: ReturnType<typeof userEvent.setup>) =>
  user.upload(screen.getByTestId("media-file-input"), new File([new Uint8Array(1000)], "a.png", { type: "image/png" }))

it("Make a thread waits for a running upload, then part 1 carries the file", async () => {
  server.use(http.post(api("/api/assistant/edit"), () => HttpResponse.json(threadAnswer)))
  const requests = captureRequests()
  const user = userEvent.setup({ delay: null })
  open()
  await act(async () => {})

  await upload(user)
  await user.click(screen.getByRole("button", { name: "AI assistant" }))
  await user.click(screen.getByRole("button", { name: "Make a thread with AI" }))
  expect(toast.info).toHaveBeenCalledWith(WAIT)
  expect(await requests.count("/api/assistant/edit")).toBe(0)
  expect(screen.queryAllByTestId("thread-part")).toHaveLength(0)

  await act(async () => landUpload(landed))
  await user.click(screen.getByRole("button", { name: "Make a thread with AI" }))
  const parts = await screen.findAllByTestId("thread-part")
  expect(parts).toHaveLength(3)
  expect(within(parts[0]).getByRole("img")).toHaveAttribute("src", expect.stringContaining("m-new"))
})

it("no file starts while the assistant works; after the answer the parts take media", async () => {
  let answer: () => void = () => {}
  const held = () => new Promise<void>((resolve) => { answer = resolve })
  server.use(http.post(api("/api/assistant/edit"), async () => {
    await held()
    return HttpResponse.json(threadAnswer)
  }))
  const user = userEvent.setup({ delay: null })
  open()
  await act(async () => {})

  await user.click(screen.getByRole("button", { name: "AI assistant" }))
  expect(screen.getByTestId("composer-media-menu")).toBeEnabled()
  await user.click(screen.getByRole("button", { name: "Make a thread with AI" }))
  expect(screen.getByTestId("composer-media-menu")).toBeDisabled()
  expect(screen.getByTestId("composer-create-image")).toBeDisabled()
  await act(async () => answer())

  const parts = await screen.findAllByTestId("thread-part")
  expect(parts).toHaveLength(3)
  const partControls = () => within(screen.getAllByTestId("thread-part")[0])
  // The part card's one Media menu (upload, From library) and its AI image.
  expect(partControls().getByTestId("composer-media-menu")).toBeEnabled()
  expect(partControls().getByTestId("composer-create-image")).toBeEnabled()

  // A parts edit on the thread: its parts' media controls wait for the answer too.
  await user.type(screen.getByPlaceholderText("Ask the assistant…"), "Shorter")
  await user.click(screen.getByRole("button", { name: "Send" }))
  expect(partControls().getByTestId("composer-media-menu")).toBeDisabled()
  expect(partControls().getByTestId("composer-create-image")).toBeDisabled()
  await act(async () => answer())
  await waitFor(() => expect(partControls().getByTestId("composer-media-menu")).toBeEnabled())
})

// The last guard: the controls are disabled, but an upload still met by the
// answer (the file input reached directly here) is not overwritten.
it("an upload started while Make a thread runs: the answer is not applied", async () => {
  let answer: () => void = () => {}
  server.use(http.post(api("/api/assistant/edit"), async () => {
    await new Promise<void>((resolve) => { answer = resolve })
    return HttpResponse.json(threadAnswer)
  }))
  const user = userEvent.setup({ delay: null })
  open()
  await act(async () => {})

  await user.click(screen.getByRole("button", { name: "AI assistant" }))
  await user.click(screen.getByRole("button", { name: "Make a thread with AI" }))
  await upload(user)
  await act(async () => answer())

  expect(await screen.findByText(WAIT)).toBeInTheDocument()
  expect(screen.queryAllByTestId("thread-part")).toHaveLength(0)
  expect(screen.getByPlaceholderText("Write your post...")).toHaveValue("One. Two. Three.")
})
