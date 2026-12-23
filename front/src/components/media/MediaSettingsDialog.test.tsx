/** Media settings: the three auto-delete periods behind the gear, a shorter one
 * previewed first; what a cleanup or delete touches, as links; keeping a file. */
import { http, HttpResponse } from "msw"
import { describe, expect, it, vi } from "vitest"

import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render"
import { postsListPostUrl } from "@/lib/postsListUrl"
import type { MediaAsset, MediaAssetDetail } from "@/services/mediaLibrary"

import { ImpactSummary } from "./ImpactSummary"
import { MediaPreviewDialog } from "./MediaPreviewDialog"
import { ExpiredMediaTile } from "@/components/post/ExpiredMediaTile"
import { MediaGallery } from "@/components/post/MediaGallery"
import { PreviewMediaItem } from "@/components/post/NetworkPreviewBits"
import { calendarMediaOf, firstScheduledMedia } from "@/lib/postMedia"
import { getScheduledPost } from "@/services/scheduled-posts"
import { backendPostMedia, backendScheduledPost } from "@/test/factories/backend"
import type { PostMedia } from "@/types/post"

import { MediaSettingsButton } from "./MediaSettingsDialog"

// The admin's "Feature on site" reads the signed-in account; these tests render no auth and
// judge the dialog itself — the button has its own QA.
vi.mock("@/components/showcase/FeatureOnSite", () => ({ useFeatureOnSite: () => ({ item: null, dialog: null }) }))

const ID = "a55e7000-0000-4000-8000-000000000001"
const file = (over: Partial<MediaAsset>): MediaAsset => ({
  id: ID, url: "https://cdn.test/u/library/a.jpg", media_type: "image", mime_type: "image/jpeg", file_size: 2048,
  file_name: "sunrise.jpg", created_at: "2026-11-20T10:00:00Z", used_in_posts: 0, ...over,
})

const PERIODS = { drafts: 0, published: 30, library: 0 }

async function openSettings(onChanged = vi.fn()) {
  renderWithProviders(<MediaSettingsButton onChanged={onChanged} />)
  await userEvent.click(screen.getByRole("button", { name: "Media settings" }))
  return { dialog: await screen.findByRole("dialog", { name: "Media settings" }), onChanged }
}

/** The saves sent: PUTs to the periods, never their GET or preview. */
const saves = async (requests: ReturnType<typeof captureRequests>) =>
  (await requests.matching(/\/retention$/)).filter((request) => request.method === "PUT").map((request) => request.jsonBody)

async function choose(dialog: HTMLElement, label: string, option: string) {
  await userEvent.click(within(dialog).getByRole("combobox", { name: label }))
  await userEvent.click(await screen.findByRole("option", { name: option }))
}

describe("Media settings", () => {
  it("shows the three periods and saves a longer one at once", async () => {
    const requests = captureRequests()
    server.use(
      http.get(api("/api/media-library/retention"), () => HttpResponse.json(PERIODS)),
      http.put(api("/api/media-library/retention"), () => HttpResponse.json({ ...PERIODS, published: 90 })),
    )
    const { dialog, onChanged } = await openSettings()
    expect(await within(dialog).findByRole("combobox", { name: "Delete after a draft sits unedited for" })).toHaveTextContent("Never")
    expect(within(dialog).getByRole("combobox", { name: "Delete after a post is published" })).toHaveTextContent("30 days")
    expect(within(dialog).getByRole("combobox", { name: "Delete them after" })).toHaveTextContent("Never")
    await choose(dialog, "Delete after a post is published", "90 days")
    expect(await saves(requests)).toEqual([{ published: 90 }])
    expect(within(dialog).getByRole("combobox", { name: "Delete after a post is published" })).toHaveTextContent("90 days")
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it("previews what a shorter period deletes before it applies, per period", async () => {
    const requests = captureRequests()
    server.use(
      http.get(api("/api/media-library/retention"), () => HttpResponse.json(PERIODS)),
      http.get(api("/api/media-library/retention/preview"), () => HttpResponse.json({
        files: 2, bytes: 4096, posts: [{ id: "p1", title: "Old draft" }, { id: "p2", title: "" }], chats: [],
      })),
      http.put(api("/api/media-library/retention"), () => HttpResponse.json({ ...PERIODS, library: 90 })),
    )
    const { dialog, onChanged } = await openSettings()
    await within(dialog).findByRole("combobox", { name: "Delete them after" })
    await choose(dialog, "Delete them after", "90 days")
    const row = within(dialog).getByTestId("media-retention-library")
    expect(within(row).getByRole("link", { name: "Old draft" })).toBeInTheDocument()
    expect(within(row).getByRole("link", { name: "Post without text" })).toHaveAttribute("href", expect.stringContaining("p2"))
    expect((await requests.matching("/retention/preview"))[0].searchParams).toEqual({ kind: "library", days: "90" })
    expect(await saves(requests)).toEqual([])
    await userEvent.click(within(row).getByRole("button", { name: "Apply cleanup setting" }))
    expect(await saves(requests)).toEqual([{ library: 90 }])
    expect(within(row).queryByTestId("media-impact")).toBeNull()
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it("says when a setting could not load or save", async () => {
    server.use(http.get(api("/api/media-library/retention"), () => HttpResponse.json({ detail: "x" }, { status: 500 })))
    const { dialog } = await openSettings()
    expect(await within(dialog).findByRole("alert")).toBeInTheDocument()
    server.use(
      http.get(api("/api/media-library/retention"), () => HttpResponse.json(PERIODS)),
      http.put(api("/api/media-library/retention"), () => HttpResponse.json({ detail: "x" }, { status: 500 })),
    )
    await userEvent.click(within(dialog).getByRole("button", { name: "Try again" }))
    await choose(dialog, "Delete after a post is published", "Never")
    expect(await within(within(dialog).getByTestId("media-retention-published")).findByRole("alert")).toBeInTheDocument()
  })
  it("opens from a post's link (?settings=1) once, then drops the param", async () => {
    server.use(http.get(api("/api/media-library/retention"), () => HttpResponse.json(PERIODS)))
    window.history.replaceState(null, "", "/media-library?settings=1")
    renderWithProviders(<MediaSettingsButton onChanged={vi.fn()} />)
    expect(await screen.findByRole("dialog", { name: "Media settings" })).toBeInTheDocument()
    expect(window.location.search).toBe("")
    window.history.replaceState(null, "", "/")
  })
})

describe("a post's file the auto-delete took", () => {
  const removed = (over: Partial<PostMedia>): PostMedia => ({
    id: "m1", publicUrl: "", mediaType: "image", mimeType: "image/jpeg", fileSize: 1, fileName: "a.jpg",
    status: "removed", position: 0, uploadedAt: null, expiresAt: null, ...over,
  })

  it("says the media settings deleted it and links to them; another removal stays Media expired", () => {
    const { unmount } = renderWithProviders(<ExpiredMediaTile item={removed({ removedReason: "retention" })} onRemove={vi.fn()} />)
    expect(screen.getByTestId("media-retention-removed")).toHaveTextContent(
      /^Deleted automatically by your media settings\. Change them in Media\.$/,
    )
    expect(screen.getByRole("link", { name: "Change them in Media" })).toHaveAttribute("href", "/media-library?settings=1")
    expect(screen.getByRole("button", { name: "Remove" })).toBeInTheDocument()
    unmount()
    renderWithProviders(<ExpiredMediaTile item={removed({})} />)
    expect(screen.getByText("Media expired")).toBeInTheDocument()
  })

  it("shows in a read-only preview (the peek's gallery, a feed preview); another removal stays hidden there", () => {
    const { unmount } = renderWithProviders(
      <MediaGallery media={[removed({ id: "kept-note", removedReason: "retention" }), removed({ id: "expired" })]} />,
    )
    expect(screen.getByTestId("media-retention-removed")).toBeInTheDocument()
    expect(screen.queryByText("Media expired")).toBeNull()
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull()
    unmount()
    const { unmount: unmountNote } = renderWithProviders(<PreviewMediaItem item={removed({ removedReason: "retention" })} />)
    expect(screen.getByTestId("preview-media-removed")).toHaveTextContent(/Deleted automatically by your media settings/)
    expect(screen.queryByRole("img")).toBeNull()
    unmountNote()
    // Another removal draws nothing there, never a broken image.
    const { container } = renderWithProviders(<PreviewMediaItem item={removed({})} />)
    expect(container.querySelector("img, video, [data-testid=preview-media-removed]")).toBeNull()
  })

  it("comes with a delivery's own read, and no calendar thumbnail draws a removed file", async () => {
    const gone = Object.assign(backendPostMedia({ status: "removed", public_url: "", position: 0 }), { removed_reason: "retention" })
    const photo = backendPostMedia({ position: 1 })
    const raw = backendScheduledPost({ post_media: [gone, photo] })
    server.use(http.get(api(`/api/v1/scheduled-posts/${raw.id}`), () => HttpResponse.json(raw)))
    const row = await getScheduledPost(raw.id)
    expect(row.postMedia.map((m) => [m.status, m.removedReason])).toEqual([["removed", "retention"], ["uploaded", undefined]])
    expect(firstScheduledMedia(row)?.url).toBe(photo.public_url)
    expect(calendarMediaOf(row.postMedia, [])?.map((m) => m.url)).toEqual([photo.public_url])
    expect(calendarMediaOf([removed({})], [{ media: [removed({ id: "x", publicUrl: "https://cdn.test/b.jpg", status: "uploaded" })] }])?.map((m) => m.url))
      .toEqual(["https://cdn.test/b.jpg"])
  })
})

describe("ImpactSummary", () => {
  it("links each post and chat, names an untitled chat, and folds the rest into +N more", () => {
    const posts = Array.from({ length: 7 }, (_, i) => ({ id: `p${i}`, title: `Post ${i}` }))
    renderWithProviders(<ImpactSummary impact={{
      files: 1, bytes: 2048, posts, chats: [{ id: "s1", title: "Launch week" }, { id: "s2", title: "" }],
    }} />)
    expect(screen.getByRole("link", { name: "Post 0" })).toHaveAttribute("href", "/calendar?view=list&focus=p0")
    expect(screen.queryByRole("link", { name: "Post 5" })).toBeNull()
    expect(screen.getByText("+2 more")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Launch week" })).toHaveAttribute("href", "/studio/s1")
    expect(screen.getByRole("link", { name: "Untitled chat" })).toHaveAttribute("href", "/studio/s2")
  })
})

describe("Media settings default folder", () => {
  it("saves where new files from posts, chat and AI land, at once, and keeps the old choice when the save fails", async () => {
    const requests = captureRequests()
    const inbox = { id: "f0000000-0000-4000-8000-000000000001", name: "Inbox", parent_id: null, created_at: "2026-11-20T10:00:00Z" }
    const kiln = { id: "f0000000-0000-4000-8000-000000000002", name: "Kiln", parent_id: inbox.id, created_at: "2026-11-20T10:00:00Z" }
    let fail = false
    server.use(
      http.get(api("/api/media-library/retention"), () => HttpResponse.json(PERIODS)),
      http.get(api("/api/media-library/folders"), () => HttpResponse.json([inbox, kiln])),
      http.patch(api("/api/media-library/settings"), async ({ request }) => fail
        ? HttpResponse.json({ detail: "Folder not found." }, { status: 404 })
        : HttpResponse.json(await request.json())),
    )
    const { dialog } = await openSettings()
    const label = "Save new files from posts, chat and AI to:"
    const select = await within(dialog).findByRole("combobox", { name: label })
    expect(select).toHaveTextContent("General")
    await choose(dialog, label, "Kiln")
    const patches = async () => (await requests.matching(/\/settings$/)).filter((r) => r.method === "PATCH").map((r) => r.jsonBody)
    expect(await patches()).toEqual([{ default_folder_id: kiln.id }])
    expect(within(dialog).getByRole("combobox", { name: label })).toHaveTextContent("Kiln")
    fail = true
    await choose(dialog, label, "General")
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Folder not found.")
    expect(within(dialog).getByRole("combobox", { name: label })).toHaveTextContent("Kiln")
  })
})

/** The file's own record (GET /api/media-library/{id}) the preview loads on open. */
const detail = (over: Partial<MediaAssetDetail> = {}): MediaAssetDetail => ({
  ...file({}), duplicate: false, keep_in_library: true, source: "upload", posts: [], folder: null, ai: null, ...over,
} as MediaAssetDetail)
const detailReturns = (body: MediaAssetDetail | (() => Response), periods: Partial<typeof PERIODS> = {}) => server.use(
  http.get(api(`/api/media-library/${ID}`), () => (typeof body === "function" ? body() : HttpResponse.json(body))),
  http.get(api("/api/media-library/retention"), () => HttpResponse.json({ ...PERIODS, ...periods })),
)

describe("MediaPreviewDialog keep", () => {
  it("shows when a file from a post goes and keeps it on request", async () => {
    detailReturns(detail())
    const requests = captureRequests()
    server.use(http.patch(api(`/api/media-library/${ID}`), () => HttpResponse.json(file({ keep_in_library: true, auto_delete_at: null }))))
    const changed: MediaAsset[] = []
    renderWithProviders(<MediaPreviewDialog asset={file({ keep_in_library: false, auto_delete_at: new Date(Date.now() + 3 * 86_400_000).toISOString() })}
      onClose={() => undefined} onChanged={(asset) => changed.push(asset)} onDelete={() => undefined} />)
    expect(screen.getByTestId("media-preview-deletes")).toHaveTextContent(/^Auto-delete[A-Z][a-z]{2} \d{1,2}, \d{4}$/)
    await userEvent.click(screen.getByRole("button", { name: "More actions" }))
    await userEvent.click(await screen.findByRole("menuitem", { name: /^Use library auto-delete settings/ }))
    expect(changed).toEqual([expect.objectContaining({ keep_in_library: true, auto_delete_at: null })])
    expect((await requests.matching("/media-library")).filter((r) => r.method === "PATCH")[0].jsonBody).toEqual({ keep_in_library: true })
  })

  it("says Soon for a file past its date or under an hour from it", () => {
    detailReturns(detail())
    for (const at of [Date.now() - 8 * 86_400_000, Date.now() + 30 * 60_000]) {
      const { unmount } = renderWithProviders(<MediaPreviewDialog asset={file({ keep_in_library: false, auto_delete_at: new Date(at).toISOString() })}
        onClose={() => undefined} onChanged={() => undefined} onDelete={() => undefined} />)
      expect(screen.getByTestId("media-preview-deletes")).toHaveTextContent(/^Auto-deleteSoon$/)
      unmount()
    }
  })

  it("offers to let a kept file go", async () => {
    detailReturns(detail())
    renderWithProviders(<MediaPreviewDialog asset={file({ keep_in_library: true, auto_delete_at: null })}
      onClose={() => undefined} onChanged={() => undefined} onDelete={() => undefined} />)
    expect(screen.getByTestId("media-preview-deletes")).toHaveTextContent(/^Auto-deleteKept until you delete it$/)
    await userEvent.click(screen.getByRole("button", { name: "More actions" }))
    expect(await screen.findByRole("menuitem", { name: /^Use post auto-delete settings/ })).toBeInTheDocument()
  })

  it.each([
    [false, {}, "Use library auto-delete settingsLibrary auto-delete is off: it stays until you delete it."],
    [false, { library: 90 }, "Use library auto-delete settingsDeleted after 90 days unused, never while a draft uses it."],
    [true, {}, "Use post auto-delete settingsDeleted after 30 days unused, never while a draft uses it."],
    [true, { drafts: 60 }, "Use post auto-delete settingsDeleted after 30 days unused, or 60 days after its draft was last edited."],
    [true, { drafts: 60, published: 0 }, "Use post auto-delete settingsDeleted only 60 days after its draft was last edited."],
    [true, { published: 0 }, "Use post auto-delete settingsPost auto-delete is off: it stays until you delete it."],
  ])("says what the auto-delete switch puts the file under (in the library: %s, %o)", async (kept, periods, text) => {
    detailReturns(detail(), periods)
    renderWithProviders(<MediaPreviewDialog asset={file({ keep_in_library: kept })}
      onClose={() => undefined} onChanged={() => undefined} onDelete={() => undefined} />)
    await userEvent.click(screen.getByRole("button", { name: "More actions" }))
    await waitFor(async () => expect(await screen.findByTestId("media-preview-keep")).toHaveTextContent(text))
  })
})

describe("MediaPreviewDialog details", () => {
  const preview = (asset: MediaAsset) => renderWithProviders(
    <MediaPreviewDialog asset={asset} onClose={() => undefined} onChanged={() => undefined} onDelete={() => undefined} />)

  it("shows an AI image's model, prompt, folder and every post, each opening that post", async () => {
    const posts = Array.from({ length: 12 }, (_, n) => ({
      id: `p-${n}`, status: n === 0 ? "published" as const : "draft" as const, date: "2026-11-21T09:00:00Z",
      excerpt: `Post number ${n}`, accounts: [{ id: "acc", platform: "x", username: "kiln", display_name: "Kiln", avatar_url: null }],
    }))
    detailReturns(detail({
      source: "ai", used_in_posts: 12, posts, folder: { id: "f1", name: "Launch" },
      ai: { model_id: "google/gemini-nano-banana-3", model_name: "Nano Banana 3", prompt: "A red bicycle on a blue wall", created_at: "2026-11-20T09:59:00Z", kind: "image", inputs: [] },
    }))
    preview(file({ source: "ai", folder_id: "f1", width: 1024, height: 768, ai: { model_id: "google/gemini-nano-banana-3", model_name: "Nano Banana 3" } }))
    // What the list carried shows at once; the record's facts after it loads.
    expect(screen.getByTestId("media-preview-source")).toHaveTextContent(/^SourceAI-generated$/)
    expect(screen.getByTestId("media-preview-model")).toHaveTextContent(/^ModelNano Banana 3$/)
    expect(screen.getByTestId("media-preview-posts-loading")).toBeInTheDocument()
    expect(await screen.findByTestId("media-preview-prompt")).toHaveTextContent(/^A red bicycle on a blue wall$/)
    expect(screen.getByTestId("media-preview-folder")).toHaveTextContent(/^FolderLaunch$/)
    const links = within(screen.getByTestId("media-preview-posts")).getAllByTestId("media-tile-post-link")
    expect(links).toHaveLength(12)
    expect(links[0]).toHaveAttribute("href", postsListPostUrl("p-0", "published"))
    expect(links[1]).toHaveAttribute("href", postsListPostUrl("p-1", "drafts"))
  })

  it("says a plain upload in General is in no post yet", async () => {
    detailReturns(detail())
    preview(file({}))
    expect(await screen.findByText("Not used in any post yet")).toBeInTheDocument()
    expect(screen.getByTestId("media-preview-source")).toHaveTextContent(/^SourceUploaded$/)
    expect(screen.getByTestId("media-preview-folder")).toHaveTextContent(/^FolderGeneral$/)
    expect(screen.queryByTestId("media-preview-model")).toBeNull()
  })

  it("shows a failed load with a retry that loads it", async () => {
    let fail = true
    detailReturns(() => (fail ? HttpResponse.json({ detail: "Server error" }, { status: 500 }) : HttpResponse.json(detail())))
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined)
    preview(file({}))
    const alert = await screen.findByRole("alert", {}, { timeout: 4000 })
    fail = false
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }))
    expect(await screen.findByText("Not used in any post yet")).toBeInTheDocument()
    quiet.mockRestore()
  })
})
