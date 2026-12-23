import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { changeMediaPicture, deleteMedia, getPostMedia, uploadFile } from "@/services/media"
import { getPost } from "@/services/posts"
import { getSession } from "@/services/sessions"
import { listScheduledPosts } from "@/services/scheduled-posts"
import { makeScheduledPost } from "@/test/factories/scheduling"
import { makeBlueskyConnector, makeXConnector } from "@/test/factories/connectors"
import { makePostMedia } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { ApiError } from "@/services/api"
import { userEvent } from "@/test/render"
import type { SessionPost } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

// After a board card's first save, a new image belongs to its saved draft: only
// the first save copies the shadow's media across, so one uploaded to the shadow
// later never reached the draft (the posts list, Edit & Schedule) and hung off a copy.
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/sessions", () => ({ updateSessionPost: vi.fn(), getSession: vi.fn(async () => ({ id: "studio-session" })) }))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  createSessionShadow: vi.fn(),
  getPost: vi.fn(async (id: string) => ({ id, content: "Part one", media: [], segments: [] })),
}))
vi.mock("@/services/media", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/media")>(),
  uploadFile: vi.fn(async () => ({
    id: "m-new", public_url: "https://cdn/m-new", media_type: "image", mime_type: "image/png",
    file_size: 1000, file_name: "a.png", status: "ready", position: 0,
    uploaded_at: "2026-11-15T10:30:00Z", expires_at: null,
  })),
  getPostMedia: vi.fn(async () => []),
  deleteMedia: vi.fn(async () => undefined),
  changeMediaPicture: vi.fn(),
}))
// The window itself is BackdropDialog.test's: here its result only.
vi.mock("@/components/media/backdrop/useBackdropWindow", () => ({
  useBackdropWindow: (_source: string, onDone: (image: object, target: object) => void) => ({
    start: (target: object) => onDone({ id: "framed-asset" }, target), dialog: null,
  }),
}))
// Re-upload's native file picker answers with a new video.
vi.mock("@/components/post/pickReplacementMedia", () => ({
  pickReplacementMedia: (onFiles: (files: File[]) => void) =>
    onFiles([new File([new Uint8Array(1000)], "new.mp4", { type: "video/mp4" })]),
}))

const post = {
  id: "post-one", post: "A post about tea", parts: null, isThread: false,
  model: null, dbPostId: "shadow-1", perConnectionSettings: {},
} as SessionPost

const saved = {
  ...post,
  placement: { state: "draft_saved", at: null, connectionIds: [], postId: "saved-draft" },
} as SessionPost

beforeEach(() => {
  vi.clearAllMocks()
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(globalThis as { CSS?: unknown }).CSS = css
})

function dropImage() {
  const file = new File([new Uint8Array(1000)], "a.png", { type: "image/png" })
  fireEvent.change(screen.getByTestId("media-file-input"), { target: { files: [file] } })
}

describe("Studio card media", () => {
  it.each([
    ["a post", post, "m-1"],
    ["a thread's second part", { ...post, parts: ["Part one", "Part two"], isThread: true } as SessionPost, "m-2"],
  ])("puts the picture of %s on a background right on the card", async (_name, card, mediaId) => {
    const image = makePostMedia({ id: mediaId, altText: "Bare", status: "uploaded" })
    const raw = (url: string) => ({
      id: mediaId, public_url: url, media_type: "image", mime_type: "image/jpeg", file_size: 1000,
      file_name: "a.jpg", status: "uploaded", position: 0, uploaded_at: null, expires_at: null, alt_text: "Bare",
    }) as never
    vi.mocked(getPostMedia).mockResolvedValueOnce([raw("https://cdn/bare")] as never)
    vi.mocked(getPost).mockResolvedValue({ id: "shadow-1", content: "Part one", media: [], segments: [{ id: "seg-2", content: "Part two", media: card.isThread ? [image] : [] }] } as never)
    vi.mocked(changeMediaPicture).mockResolvedValue(raw("https://cdn/framed"))
    renderWith(<SessionPostCard post={card} sessionId="studio-session" onRegenerate={vi.fn()} />, { auth: true, referenceData: true })
    fireEvent.click(await screen.findByTestId("media-put-on-background"))
    await waitFor(() => expect(changeMediaPicture).toHaveBeenCalledWith("shadow-1", mediaId, "framed-asset", "studio-session"))
    await waitFor(() => expect(screen.getByAltText("Bare")).toHaveAttribute("src", expect.stringContaining("framed")))
  })

  it.each([
    ["a saved card uploads to its saved draft", saved, "saved-draft"],
    ["an unsaved card uploads to its shadow", post, "shadow-1"],
  ])("%s", async (_name, card, target) => {
    renderWith(<SessionPostCard post={card} sessionId="studio-session" onRegenerate={vi.fn()} />, {
      auth: true, referenceData: true,
    })
    await waitFor(() => expect(getPostMedia).toHaveBeenCalledWith(target))
    expect(getPostMedia).not.toHaveBeenCalledWith(target === "saved-draft" ? "shadow-1" : "saved-draft")

    dropImage()

    await waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(1))
    expect(vi.mocked(uploadFile).mock.calls[0][0]).toBe(target)
  })

  // A thread's parts and their media are the saved draft's too: the parts save
  // re-homes each part's media there, so the posts list and Edit & Schedule show part 2's image.
  it.each([
    ["a saved thread reads and uploads its parts on its saved draft", saved, "saved-draft"],
    // An edit's response carries no board placement: the saved draft id still holds.
    ["a saved thread after an edit (no placement in the response)", { ...post, savedDraftId: "saved-draft" }, "saved-draft"],
    ["an unsaved thread on its shadow", post, "shadow-1"],
  ])("%s", async (_name, card, target) => {
    const thread = { ...card, parts: ["Part one", "Part two"], isThread: true } as SessionPost
    renderWith(<SessionPostCard post={thread} sessionId="studio-session" onRegenerate={vi.fn()} />, {
      auth: true, referenceData: true,
    })
    await waitFor(() => expect(getPost).toHaveBeenCalledWith(target))
    expect(getPost).not.toHaveBeenCalledWith(target === "saved-draft" ? "shadow-1" : "saved-draft")
    expect(getPostMedia).not.toHaveBeenCalledWith(target === "saved-draft" ? "shadow-1" : "saved-draft")
  })

  // An image regenerated onto a thread took the old one's place, but the card
  // showed the old one until a reload — a media change bumps mediaRev, never updatedAt.
  it("a thread shows the image that took the old one's place when its mediaRev changes", async () => {
    const thread = { ...post, parts: ["Part one", "Part two"], isThread: true, mediaRev: 1 } as SessionPost
    const showing = (alt: string) => vi.mocked(getPost).mockImplementation(async (id: string) => ({
      id, content: "Part one", media: [makePostMedia({ altText: alt })], segments: [{ id: "seg-2", content: "Part two", media: [] }],
    }) as never)
    showing("Old image")
    const { rerender } = renderWith(<SessionPostCard post={thread} sessionId="studio-session" onRegenerate={vi.fn()} />, {
      auth: true, referenceData: true,
    })
    await waitFor(() => expect(screen.getByAltText("Old image")).toBeInTheDocument())

    showing("New image")
    rerender(<SessionPostCard post={{ ...thread, mediaRev: 2 }} sessionId="studio-session" onRegenerate={vi.fn()} />)

    await waitFor(() => expect(screen.getByAltText("New image")).toBeInTheDocument())
    expect(screen.queryByAltText("Old image")).toBeNull()
  })

  // Live: the X tab of an X + Bluesky thread showed its text without the
  // AI image part 1 carries on the draft, the modal and the real X post.
  it("another network's tab of a thread shows each part's media", async () => {
    const bsky = makeBlueskyConnector({ platform_username: "sky" })
    const x = makeXConnector({ platform_username: "main" })
    // An image is named by its alt text, never its file name (MediaGallery).
    const image = makePostMedia({ fileName: "planner.png", altText: "A paper planner" })
    vi.mocked(getPost).mockImplementation(async (id: string) => ({
      id, content: "Part one", media: [image], segments: [{ id: "seg-2", content: "Part two", media: [] }],
    }) as never)
    const thread = {
      ...saved, parts: ["Part one", "Part two"], isThread: true, socialConnectionId: bsky.id,
      perConnectionSettings: { [x.id]: { target: true, partsOverride: ["X one", "X two"] } },
    } as SessionPost
    renderWith(<SessionPostCard post={thread} sessionId="studio-session" connectors={[bsky, x]} onRegenerate={vi.fn()} />, {
      auth: true, referenceData: true,
    })
    await waitFor(() => expect(getPost).toHaveBeenCalledWith("saved-draft"))

    await userEvent.click(screen.getByRole("tab", { name: "@main version, draft" }))

    const parts = (await screen.findByTestId("session-post-version-text")).querySelectorAll('[data-testid="thread-part"]')
    expect(parts[0].querySelector("textarea")).toHaveValue("X one")
    await waitFor(() => expect(parts[0].querySelector("img")).toHaveAttribute("alt", "A paper planner"))
    expect(parts[1].querySelector("img")).toBeNull()
  })

  // Re-upload of a video over an expired video deleted the old row and
  // dropped the new file — the expired video still counted as the post's one video.
  it("Re-upload of a video over an expired video uploads it", async () => {
    vi.mocked(getPostMedia).mockResolvedValueOnce([{
      id: "m-old", public_url: "https://cdn/m-old", media_type: "video", mime_type: "video/mp4",
      file_size: 1000, file_name: "old.mp4", status: "removed", position: 0,
      uploaded_at: "2026-11-01T10:30:00Z", expires_at: null,
    }] as never)
    renderWith(<SessionPostCard post={post} sessionId="studio-session" onRegenerate={vi.fn()} />, {
      auth: true, referenceData: true,
    })

    const tile = await screen.findByTestId("media-expired")
    await userEvent.click(within(tile).getByRole("button", { name: "Re-upload" }))

    await waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(1))
    expect(deleteMedia).toHaveBeenCalledWith("shadow-1", "m-old", "studio-session")
    expect(vi.mocked(uploadFile).mock.calls[0][1]).toMatchObject({ name: "new.mp4" })
  })

  // The chat's image cards say where each image is — read again once a file leaves the card.
  it("a file taken off re-reads the chat", async () => {
    const onPostUpdate = vi.fn()
    vi.mocked(getPostMedia).mockResolvedValueOnce([{
      id: "m-old", public_url: "https://cdn/m-old", media_type: "video", mime_type: "video/mp4",
      file_size: 1000, file_name: "old.mp4", status: "removed", position: 0,
      uploaded_at: "2026-11-01T10:30:00Z", expires_at: null,
    }] as never)
    renderWith(
      <SessionPostCard post={post} sessionId="studio-session" onRegenerate={vi.fn()} onPostUpdate={onPostUpdate} />,
      { auth: true, referenceData: true },
    )
    await userEvent.click(within(await screen.findByTestId("media-expired")).getByRole("button", { name: "Remove" }))
    await waitFor(() => expect(onPostUpdate).toHaveBeenCalledWith({ id: "studio-session" }, { messages: true, posts: false }))
    expect(getSession).toHaveBeenCalledOnce()
  })

  // A failed tile showed its reason and no button, not even Remove.
  it("a failed upload offers Retry and Cancel; a final refusal Cancel alone", async () => {
    vi.mocked(uploadFile)
      .mockRejectedValueOnce(new Error("network down"))
      .mockRejectedValueOnce(new ApiError(413, "Too large"))
    renderWith(<SessionPostCard post={post} sessionId="studio-session" onRegenerate={vi.fn()} />, {
      auth: true, referenceData: true,
    })
    await waitFor(() => expect(getPostMedia).toHaveBeenCalledWith("shadow-1"))

    dropImage()
    const tile = await screen.findByTestId("media-upload")
    await waitFor(() => expect(tile).toHaveAttribute("data-status", "error"))
    await userEvent.click(within(tile).getByRole("button", { name: "Retry upload" }))
    await waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(2))

    // The retry met a final refusal: no Retry, its Cancel removes the tile.
    await waitFor(() => expect(screen.getByTestId("media-upload")).toHaveAttribute("data-status", "error"))
    const refused = screen.getByTestId("media-upload")
    expect(within(refused).queryByRole("button", { name: "Retry upload" })).toBeNull()
    await userEvent.click(within(refused).getByRole("button", { name: "Cancel upload" }))
    expect(screen.queryByTestId("media-upload")).toBeNull()
    expect(uploadFile).toHaveBeenCalledTimes(2)
  })

  // QA on: Retry skipped the limits a normal add meets — on X, after a 503 on
  // one file and the rest of its places filled, Retry saved one more. It reads the post as it is now.
  it.each([
    ["the post's places", "image/png", "a.png", 19, "Maximum 20 media per post"],
    ["the post's one video", "video/mp4", "a.mp4", 0, "Only one video per post"],
  ])("Retry is held by %s filled since the failure", async (_name, type, name, held, message) => {
    vi.mocked(getPostMedia).mockResolvedValueOnce(Array.from({ length: held }, (_, i) => ({
      id: `m-${i}`, public_url: `https://cdn/m-${i}`, media_type: "image", mime_type: "image/png",
      file_size: 1000, file_name: `${i}.png`, status: "ready", position: i,
      uploaded_at: "2026-11-01T10:30:00Z", expires_at: null,
    })) as never)
    vi.mocked(uploadFile)
      .mockRejectedValueOnce(new ApiError(503, "Unavailable"))
      .mockResolvedValueOnce({
        id: "m-other", public_url: "https://cdn/m-other", media_type: type.split("/")[0], mime_type: type,
        file_size: 1000, file_name: `other-${name}`, status: "ready", position: held,
        uploaded_at: "2026-11-15T10:30:00Z", expires_at: null,
      } as never)
    const x = makeXConnector({ platform_username: "main" })
    renderWith(<SessionPostCard post={{ ...post, socialConnectionId: x.id }} sessionId="studio-session" connectors={[x]} onRegenerate={vi.fn()} />, {
      auth: true, referenceData: true,
    })
    await waitFor(() => expect(getPostMedia).toHaveBeenCalledWith("shadow-1"))
    const input = screen.getByTestId("media-file-input")
    const pick = (n: string) => fireEvent.change(input, { target: { files: [new File([new Uint8Array(1000)], n, { type })] } })

    pick(name)
    const tile = await screen.findByTestId("media-upload")
    await waitFor(() => expect(tile).toHaveAttribute("data-status", "error"))
    pick(`other-${name}`)
    await waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.getAllByTestId("media-upload")).toHaveLength(1))

    await userEvent.click(within(screen.getByTestId("media-upload")).getByRole("button", { name: "Retry upload" }))

    expect(await within(screen.getByTestId("media-upload")).findByText(message)).toBeInTheDocument()
    expect(screen.getByTestId("media-upload")).toHaveAttribute("data-status", "error")
    expect(uploadFile).toHaveBeenCalledTimes(2)
  })
})

// An admin's read-only chat — the owner's media came with the session read; the card
// shows it and never calls the owner-only media and post reads (they 404 for the admin).
describe("Studio card media in a read-only (admin) view", () => {
  const wire = (id: string, alt: string) => ({
    id, public_url: `https://cdn/${id}.png`, media_type: "image" as const, mime_type: "image/png",
    file_size: 1000, file_name: `${id}.png`, status: "uploaded" as const, position: 0,
    uploaded_at: "2026-11-15T10:30:00Z", expires_at: null, alt_text: alt,
  })

  it("a post shows the owner's image without the media read", async () => {
    const card = { ...post, readOnlyMedia: { media: [wire("m1", "Owner image")], parts: null } } as SessionPost
    renderWith(<SessionPostCard post={card} sessionId="studio-session" />, { auth: true, referenceData: true })
    expect(await screen.findByAltText("Owner image")).toBeInTheDocument()
    expect(getPostMedia).not.toHaveBeenCalled()
  })

  it("a thread shows each part's media without the post read", async () => {
    const card = {
      ...post, parts: ["Part one", "Part two"], isThread: true,
      readOnlyMedia: {
        media: [wire("m1", "Part one image"), wire("m2", "Part two image")],
        parts: [{ content: "Part one", media: [wire("m1", "Part one image")] },
          { segmentId: "seg-2", content: "Part two", media: [wire("m2", "Part two image")] }],
      },
    } as SessionPost
    renderWith(<SessionPostCard post={card} sessionId="studio-session" />, { auth: true, referenceData: true })
    expect(await screen.findByAltText("Part one image")).toBeInTheDocument()
    expect(await screen.findByAltText("Part two image")).toBeInTheDocument()
    expect(getPost).not.toHaveBeenCalled()
    expect(getPostMedia).not.toHaveBeenCalled()
  })

  it("a queued card shows the owner's delivery rows without the scheduled-posts read", async () => {
    const rows = ["acc-x", "acc-sky"].map((id) => makeScheduledPost({ postId: "saved-draft", socialConnectionId: id, status: "pending" }))
    const card = { ...saved, readOnlyMedia: { media: [], parts: null }, readOnlyDeliveries: rows } as SessionPost
    renderWith(<SessionPostCard post={card} sessionId="studio-session" readOnly />, { auth: true, referenceData: true })
    // Two accounts queued: the card is a multi-channel post, as its owner sees it.
    expect((await screen.findAllByText("2 channels")).length).toBeGreaterThan(0)
    expect(listScheduledPosts).not.toHaveBeenCalled()
  })

  it("a read-only card offers no write: no Delete, no text edit, no media change", async () => {
    const card = { ...post, readOnlyMedia: { media: [wire("m1", "Owner image")], parts: null }, readOnlyDeliveries: [] } as SessionPost
    renderWith(<SessionPostCard post={card} sessionId="studio-session" readOnly />, { auth: true, referenceData: true })
    expect(await screen.findByAltText("Owner image")).toBeInTheDocument()
    expect(screen.queryByTestId(/^post-card-top-/)).toBeNull()
    for (const box of screen.getAllByRole("textbox")) expect(box).toHaveAttribute("readonly")
    expect(screen.queryByTestId("media-file-input")).toBeNull()
    expect(screen.queryByRole("button", { name: /remove|delete|re-upload|restore/i })).toBeNull()
  })

  it("the owner's card still reads its rows and edits its text", async () => {
    renderWith(<SessionPostCard post={saved} sessionId="studio-session" onRemove={vi.fn()} onRegenerate={vi.fn()} />, { auth: true, referenceData: true })
    await waitFor(() => expect(listScheduledPosts).toHaveBeenCalledWith({ postId: "saved-draft" }))
    expect(screen.getByRole("textbox")).not.toHaveAttribute("readonly")
  })

  it("a post the read found nothing for stays text-only and reads nothing", async () => {
    const card = { ...post, readOnlyMedia: { media: [], parts: null } } as SessionPost
    renderWith(<SessionPostCard post={card} sessionId="studio-session" />, { auth: true, referenceData: true })
    expect(await screen.findByText("A post about tea")).toBeInTheDocument()
    expect(getPostMedia).not.toHaveBeenCalled()
  })
})
