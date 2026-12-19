/**
 * A posts-list card's quick buttons open the composer on
 * their step — "Add media" with part 1's Media menu open, "Add post" with a new
 * part added and the cursor in it, as the editor's own add button does.
 */
import { vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
vi.mock("@/services/media", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/media")>()),
  getPostMedia: vi.fn(async () => []),
}))

import { CreatePostModal } from "@/components/post/CreatePostModal"
import { makeXConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { act, screen, waitFor } from "@/test/render"
import type { ComposerInitialStep } from "@/components/post/composerContext"

const x = makeXConnector({ id: "x-1", platform_username: "alice" })

async function openOn(initialStep?: ComposerInitialStep) {
  renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null}
      onPostCreated={vi.fn()} initialPost={makePost({ id: "post-1", content: "hello", socialConnectionId: x.id })}
      initialScheduledPosts={[]} initialScheduleMode initialStep={initialStep}
    />,
    { auth: true, referenceData: true },
  )
  await act(async () => {})
}

it("Add media: part 1's Media menu is open", async () => {
  await openOn("media")
  expect(await screen.findByTestId("composer-media-upload")).toBeVisible()
  expect(screen.getByTestId("composer-media-library")).toBeVisible()
})

it("Add post: a second part, the cursor in it", async () => {
  await openOn("add_part")
  await waitFor(() => expect(screen.getAllByTestId("thread-part")).toHaveLength(2))
  const parts = screen.getAllByTestId("thread-part")
  await waitFor(() => expect(parts[1].contains(document.activeElement)).toBe(true))
  expect(document.activeElement?.tagName).toBe("TEXTAREA")
})

it("no step: the composer opens as it always did", async () => {
  await openOn()
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)) })
  expect(screen.queryByTestId("composer-media-upload")).toBeNull()
  expect(screen.queryAllByTestId("thread-part")).toHaveLength(0)
})
