/**
 * R2F-004: a Drafts card's thread editor takes the card's own
 * media caps — an Instagram thread's part 1 takes a second video (a carousel),
 * a stored Reel still one — as the card's plain-post uploader does.
 */
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({
    user: { id: "u1", name: "Tester", avatar_url: null },
    refreshUser: vi.fn().mockResolvedValue(undefined),
  }),
}))
vi.mock("@/hooks/useReferenceData", () => ({
  useReferenceData: () => ({ data: undefined }),
}))
vi.mock("@/services/posts", () => ({
  getPost: vi.fn(async (_id: string) => makePost({ id: _id })),
  updatePost: vi.fn(async (_id: string) => makePost({ id: _id })),
  updatePostStatus: vi.fn().mockResolvedValue(undefined),
  unschedulePost: vi.fn().mockResolvedValue(undefined),
  deletePost: vi.fn().mockResolvedValue(undefined),
}))
vi.mock("@/services/media", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/media")>()),
  // An upload that never ends: what is queued is what the cap let through.
  uploadFile: vi.fn(() => new Promise(() => {})),
}))

import { toast } from "sonner"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { makeConnector, makePost, makeThreadPost, makeVideoMedia } from "@/test/factories"
import { networksCatalog } from "@/test/factories/networks"
import { mp4File } from "@/test/fakes/files"
import { renderWithProviders, screen, userEvent, within } from "@/test/render"
import { uploadFile } from "@/services/media"

import { resetPostFailureGroups } from "./PostFailureGroupSource"
import { PostCard } from "./PostCard"

const ig = makeConnector({ id: "conn-ig", platform: "instagram", platform_username: "studio" })

function instagramThread(postType?: string) {
  return makeThreadPost(
    [{ content: "one", media: [makeVideoMedia(8_000_000, { id: "v1" })] }, { content: "two" }],
    {
      id: "p1",
      status: "draft",
      socialConnectionId: ig.id,
      socialConnectionPlatform: "instagram",
      socialConnectionUsername: "studio",
      ...(postType ? { perConnectionSettings: { [ig.id]: { networkSettings: { post_type: postType } } } } : {}),
    },
  )
}

async function addVideoToPartOne(postType?: string) {
  renderWithProviders(
    <PostCard post={instagramThread(postType)} currentStatus="draft" onPostChange={vi.fn()} connectors={[ig]} />,
  )
  await userEvent.click(screen.getByText("two"))
  const part1 = screen.getAllByTestId("thread-part")[0]
  await userEvent.upload(within(part1).getByTestId("media-file-input"), mp4File(8_000_000, "b.mp4"))
}

beforeEach(() => {
  resetPostFailureGroups([])
  setNetworksCatalog(networksCatalog())
  vi.mocked(toast.error).mockClear()
  vi.mocked(uploadFile).mockClear()
})
afterEach(() => setNetworksCatalog(networksCatalog()))

describe("a Drafts card's Instagram thread", () => {
  test("part 1 takes a second video", async () => {
    await addVideoToPartOne()
    await vi.waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(1))
    expect(toast.error).not.toHaveBeenCalledWith("Only one video per post")
  })

  test("a stored Reel still takes one", async () => {
    await addVideoToPartOne("reel")
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalled())
    expect(uploadFile).not.toHaveBeenCalled()
  })
})
