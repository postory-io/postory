/**
 * A Studio chat card's thread editor takes the card's own
 * media caps, as its plain-post uploader does — an Instagram thread's part 1
 * takes a second video (a carousel); an X thread's still one.
 * An Instagram account whose stored post type is a Reel takes one.
 */
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/sessions", () => ({ updateSessionPost: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  createSessionShadow: vi.fn(),
  getPost: vi.fn(),
}))
vi.mock("@/services/media", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/media")>(),
  // An upload that never ends: what is queued is what the cap let through.
  uploadFile: vi.fn(() => new Promise(() => {})),
  getPostMedia: vi.fn(async () => []),
}))

import { toast } from "sonner"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { getPost } from "@/services/posts"
import { uploadFile } from "@/services/media"
import { makeConnector, makeVideoMedia } from "@/test/factories"
import { networksCatalog } from "@/test/factories/networks"
import { mp4File } from "@/test/fakes/files"
import { renderWith } from "@/test/render/providers"
import { screen, userEvent, waitFor, within } from "@/test/render"
import type { SessionPost } from "@/types/session"

import { SessionPostCard } from "./SessionPostCard"

async function addVideoToPartOne(platform: string, postType?: string) {
  const account = makeConnector({ id: `conn-${platform}`, platform, platform_username: "studio" })
  vi.mocked(getPost).mockImplementation(async (id: string) => ({
    id, content: "one", media: [makeVideoMedia(8_000_000, { id: "v1" })],
    segments: [{ id: "seg-2", content: "two", media: [] }],
  }) as never)
  const card = {
    id: "post-one", post: "one", parts: ["one", "two"], isThread: true, model: null,
    dbPostId: "shadow-1", socialConnectionId: account.id,
    perConnectionSettings: postType ? { [account.id]: { postType } } : {},
  } as SessionPost
  renderWith(
    <SessionPostCard post={card} sessionId="studio-session" connectors={[account]} onRegenerate={vi.fn()} />,
    { auth: true, referenceData: true },
  )
  await waitFor(() => expect(getPost).toHaveBeenCalledWith("shadow-1"))
  await userEvent.click(await screen.findByText("two"))
  const part1 = (await screen.findAllByTestId("thread-part"))[0]
  await userEvent.upload(within(part1).getByTestId("media-file-input"), mp4File(8_000_000, "b.mp4"))
}

beforeEach(() => {
  vi.clearAllMocks()
  setNetworksCatalog(networksCatalog())
})
afterEach(() => setNetworksCatalog(networksCatalog()))

describe("a Studio card's thread", () => {
  test("on Instagram, part 1 takes a second video", async () => {
    await addVideoToPartOne("instagram")
    await vi.waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(1))
    expect(toast.error).not.toHaveBeenCalled()
  })

  test("on Instagram as a Reel, part 1 takes one", async () => {
    await addVideoToPartOne("instagram", "reel")
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(uploadFile).not.toHaveBeenCalled()
  })

  test("on Instagram as a carousel, part 1 takes a second video", async () => {
    await addVideoToPartOne("instagram", "carousel")
    await vi.waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(1))
    expect(toast.error).not.toHaveBeenCalled()
  })

  test("on X, part 1 still takes one", async () => {
    await addVideoToPartOne("x")
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(uploadFile).not.toHaveBeenCalled()
  })
})
