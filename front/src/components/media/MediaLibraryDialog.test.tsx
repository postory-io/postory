import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { http, HttpResponse } from "msw"
import { toast } from "sonner"

import type { MediaAsset, MediaLibraryPage } from "@/services/mediaLibrary"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { createEvent, fireEvent, screen, userEvent, waitFor, within } from "@/test/render"
import { renderWith } from "@/test/render/providers"

import { SecondaryRailProvider, useSecondaryRailSlot } from "@/components/layout/SecondaryRail"

import { MediaLibraryDialog } from "./MediaLibraryDialog"
import LibraryRoute from "@/app/[lang]/(protected)/media-library/page"
import { LIBRARY_DRAG_TYPE } from "./useLibraryOrganization"
import { LIBRARY_PAGE_SIZE } from "./useMediaLibrary"

function asset(overrides: Partial<MediaAsset> = {}): MediaAsset {
  return {
    id: "a1",
    url: "https://cdn.test/u/library/a1.jpg",
    media_type: "image",
    mime_type: "image/jpeg",
    file_size: 2048,
    file_name: "beach.jpg",
    width: 800,
    height: 600,
    duration_seconds: null,
    alt_text: null,
    created_at: "2026-11-14T10:30:00Z",
    last_used_at: null,
    used_in_posts: 0,
    ...overrides,
  }
}

function page(items: MediaAsset[], total = items.length): MediaLibraryPage {
  return {
    items,
    total,
    usage: { files: total, bytes: items.reduce((n, a) => n + a.file_size, 0), max_bytes: 200 * 1024 * 1024, over_limit: false },
  }
}

function libraryReturns(body: MediaLibraryPage | ((url: URL) => MediaLibraryPage)) {
  server.use(
    http.get(api("/api/media-library"), ({ request }) =>
      HttpResponse.json(typeof body === "function" ? body(new URL(request.url)) : body),
    ),
  )
}

beforeEach(() => {
  // What a preview loads on open: the file's own record and the library's period (Keep's hint).
  server.use(
    http.get(api("/api/media-library/retention"), () => HttpResponse.json({ drafts: 0, published: 0, library: 0 })),
    http.get(api("/api/media-library/:id"), ({ params }) => (["folders", "settings"].includes(String(params.id))
      ? undefined : HttpResponse.json({ id: params.id, posts: [], folder: null, ai: null }))),
  )
  server.use(http.post(api("/api/media-library/delete/preview"), async ({ request }) => {
    const { asset_ids } = await request.json() as { asset_ids: string[] }
    return HttpResponse.json({ files: asset_ids.length, bytes: asset_ids.length * 2048, posts: [], chats: [] })
  }))
})

const realMatchMedia = window.matchMedia
afterEach(() => {
  window.matchMedia = realMatchMedia
  localStorage.clear()
})

/** The shell's slot beside the page, as AppShell's ShellFrame wires it: the Media page's folders are its side panel. */
function Shell({ children }: { children: React.ReactNode }) {
  const { setTarget, api } = useSecondaryRailSlot()
  return (
    <SecondaryRailProvider value={api}>
      <div ref={setTarget} data-testid="slot" />
      <div>{children}</div>
    </SecondaryRailProvider>
  )
}

/** The Media page at lg, where its Folders panel is pinned open by default. */
function renderRoute() {
  window.matchMedia = ((query: string) => ({
    matches: true, media: query, onchange: null,
    addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
  })) as never
  return renderWith(<Shell><LibraryRoute /></Shell>, { auth: true })
}

function renderDialog(props: Partial<Parameters<typeof MediaLibraryDialog>[0]> = {}) {
  const onAttached = vi.fn()
  const onOpenChange = vi.fn()
  renderWith(
    <MediaLibraryDialog open postId="p1" onAttached={onAttached} onOpenChange={onOpenChange} {...props} />,
    { auth: true },
  )
  return { onAttached, onOpenChange }
}

describe("MediaLibraryDialog", () => {
  it.each(["Media", "picker"])("shows General on the first render of an empty %s", async (surface) => {
    libraryReturns(page([]))
    if (surface === "Media") renderRoute()
    else renderDialog()

    const folders = screen.getByRole("navigation", { name: "Folders" })
    expect(within(folders).getByRole("button", { name: "General" })).toHaveAttribute("aria-current", "true")
    expect(within(folders).getAllByRole("button")).toHaveLength(1)
    // Add new folder lives in the Folders side panel's head on the Media page only; the picker makes none.
    if (surface === "Media") expect(screen.getAllByRole("button", { name: "Add new folder" })).toHaveLength(1)
    else expect(screen.queryByRole("button", { name: "Add new folder" })).not.toBeInTheDocument()
    expect(await screen.findByText("Your library is empty")).toBeInTheDocument()
    expect(screen.getByText("Upload files here or add them to a post. They will be ready to reuse.")).toBeInTheDocument()
  })

  it("opens a standalone library with upload and preview without creating a post", async () => {
    const requests = captureRequests()
    libraryReturns(page([asset()]))
    const user = userEvent.setup()
    renderRoute()
    expect(await screen.findByRole("button", { name: "Upload files" })).toBeInTheDocument()
    expect(screen.queryByText("Pick up to 4")).not.toBeInTheDocument()
    // The shell bar titles the page: no heading or line of its own.
    expect(screen.queryByRole("heading", { level: 1 })).not.toBeInTheDocument()
    expect(screen.queryByText("Files you uploaded, ready to reuse")).not.toBeInTheDocument()
    const tile = within(await screen.findByTestId("media-library-grid")).getByRole("button", { pressed: false })
    expect(tile).toHaveAttribute("draggable", "false")
    await user.click(tile)
    expect(await screen.findByRole("dialog")).toHaveTextContent("beach.jpg")
    expect((await requests.matching("/api/posts")).filter((request) => request.method === "POST")).toHaveLength(0)
  })
  it("pauses uploads with the reason while the library is over its room", async () => {
    const full = page([asset()])
    libraryReturns({ ...full, usage: { ...full.usage, bytes: 300 * 1024 * 1024, over_limit: true } })
    renderDialog()
    expect(await screen.findByText("Files you uploaded, ready to reuse")).toBeInTheDocument()
    const upload = await screen.findByRole("button", { name: "Upload files" })
    await waitFor(() => expect(upload).toBeDisabled())
    expect(upload).toHaveAccessibleDescription("Uploads are paused until your library fits.")
  })
  it("lists the files newest first with the usage counter", async () => {
    libraryReturns(page([asset({ id: "a2", file_name: "night.jpg", used_in_posts: 2 }), asset()]))
    renderDialog()

    const grid = await screen.findByTestId("media-library-grid")
    expect(within(grid).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      expect.stringContaining("night.jpg"),
      expect.stringContaining("beach.jpg"),
    ])
    expect(screen.getByText("in 2 posts", { exact: false })).toBeInTheDocument()
    expect(within(screen.getByTestId("library-usage")).getByText("4 KB / 200 MB")).toBeInTheDocument()
  })

  it("names the folder it searches once there are folders, in the field and over no match", async () => {
    server.use(http.get(api("/api/media-library/folders"), () => HttpResponse.json([{ id: "folder1", parent_id: null, name: "Campaign" }])))
    libraryReturns((url) => (url.searchParams.get("q") ? page([]) : page([asset()])))
    const user = userEvent.setup()
    renderDialog()
    await user.type(await screen.findByRole("textbox", { name: "Search in General" }), "logo")
    expect(await screen.findByText("No file in General matches that name")).toBeInTheDocument()
    await user.click(within(screen.getByRole("navigation", { name: "Folders" })).getByRole("button", { name: "Campaign" }))
    await user.type(screen.getByRole("textbox", { name: "Search in Campaign" }), "logo")
    expect(await screen.findByText("No file in Campaign matches that name")).toBeInTheDocument()
  })

  it("keeps picker selections across folders and includes each selected asset in the pick", async () => {
    server.use(http.get(api("/api/media-library/folders"), () => HttpResponse.json([
      { id: "folder1", parent_id: null, name: "Campaign" },
      { id: "folder2", parent_id: "folder1", name: "Final" },
    ])))
    libraryReturns((url) => url.searchParams.get("folder") === "folder2"
      ? page([asset({ id: "a2", file_name: "final.jpg" })])
      : page([asset({ file_name: "cover.jpg" })]))
    const user = userEvent.setup()
    const onPicked = vi.fn()
    renderDialog({ onPicked })

    await user.click(await screen.findByRole("button", { name: /^cover\.jpg/ }))
    await user.click(await screen.findByRole("button", { name: "Final" }))
    await user.click(await screen.findByRole("button", { name: /^final\.jpg/ }))
    await user.click(screen.getByRole("button", { name: "Add 2 files" }))
    expect(onPicked.mock.calls[0][0].map((entry: MediaAsset) => entry.id)).toEqual(["a1", "a2"])
  })

  it.each(["Media", "picker"])("shows each row's file count on the %s, none at 0", async (surface) => {
    libraryReturns(page([]))
    server.use(
      http.get(api("/api/media-library/folders"), () => HttpResponse.json([
        { id: "folder1", parent_id: null, name: "Campaign" },
        { id: "folder2", parent_id: "folder1", name: "Final" },
      ])),
      http.get(api("/api/media-library/folders/counts"), () => HttpResponse.json({ root: 3, folders: { folder1: 1234 } })),
    )
    if (surface === "Media") renderRoute()
    else renderDialog()

    const folders = screen.getByRole("navigation", { name: "Folders" })
    expect(await within(folders).findByRole("button", { name: "General, 3 files" })).toBeInTheDocument()
    expect(within(folders).getByRole("button", { name: "Campaign, 1,234 files" })).toBeInTheDocument()
    expect(within(within(folders).getByRole("button", { name: "Final" })).queryByTestId("library-folder-count")).toBeNull()
    if (surface === "Media") return
    // The phone's folder picker carries the same counts.
    await userEvent.setup().click(screen.getByTestId("library-folder-select"))
    expect(await screen.findByRole("menuitem", { name: "Campaign, 1,234 files" })).toBeInTheDocument()
    expect(screen.getByRole("menuitem", { name: "General, 3 files" })).toBeInTheDocument()
  })

  it("moves all checked files when one of them is dropped on a folder", async () => {
    const requests = captureRequests()
    const files = [asset({ file_name: "cover.jpg" }), asset({ id: "a2", file_name: "final.jpg" })]
    libraryReturns(page(files))
    let moved = false
    server.use(
      http.get(api("/api/media-library/folders"), () => HttpResponse.json([{ id: "folder1", parent_id: null, name: "Campaign" }])),
      http.get(api("/api/media-library/folders/counts"), () => HttpResponse.json(moved ? { root: 0, folders: { folder1: 2 } } : { root: 2, folders: {} })),
      http.post(api("/api/media-library/move"), () => {
        moved = true
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const user = userEvent.setup()
    renderRoute()
    await user.click(await screen.findByRole("checkbox", { name: "Select cover.jpg" }))
    await user.click(screen.getByRole("checkbox", { name: "Select final.jpg" }))

    const source = screen.getByRole("button", { name: /^cover\.jpg/ })
    const folder = await screen.findByRole("button", { name: "Campaign" })
    const navigation = screen.getByRole("navigation", { name: "Folders" })
    vi.spyOn(navigation, "getBoundingClientRect").mockReturnValue(new DOMRect(8, 32, 200, 90))
    const dataTransfer = { setData: vi.fn(), setDragImage: vi.fn(), types: [LIBRARY_DRAG_TYPE] }
    expect(source).toHaveAttribute("draggable", "true")
    fireEvent.dragStart(source, { dataTransfer })
    const preview = screen.getByTestId("library-drag-preview")
    expect(preview.querySelector("img")).toHaveAttribute("src", files[0].url)
    expect(within(preview).getByTestId("library-drag-count")).toHaveTextContent(/^2$/)
    expect(source.closest("li")).toHaveAttribute("data-dragging", "true")
    expect(screen.getByRole("button", { name: /^final\.jpg/ }).closest("li")).toHaveAttribute("data-dragging", "true")
    expect(dataTransfer.setDragImage).toHaveBeenCalledWith(screen.getByTestId("library-native-ghost"), 0, 0)
    fireEvent.dragOver(folder, { dataTransfer })
    expect(folder).toHaveAttribute("data-drop-target", "true")
    expect(preview).toHaveStyle({ left: "220px", width: "64px" })
    fireEvent.dragEnd(source, { dataTransfer })
    expect(folder).not.toHaveAttribute("data-drop-target")
    expect(source.closest("li")).not.toHaveAttribute("data-dragging")
    expect(screen.queryByTestId("library-drag-preview")).not.toBeInTheDocument()
    expect(await requests.count("/api/media-library/move")).toBe(0)
    fireEvent.dragStart(source, { dataTransfer })
    fireEvent.dragOver(folder, { dataTransfer })
    fireEvent.drop(folder, { dataTransfer })

    await waitFor(async () => expect((await requests.matching("/api/media-library/move")).map((request) => request.jsonBody)).toEqual([
      { asset_ids: ["a1", "a2"], folder_id: "folder1" },
    ]))
    await waitFor(() => expect(screen.queryByRole("button", { name: "Move selected (2)" })).not.toBeInTheDocument())
    // The rows' counts follow the move.
    expect(await within(navigation).findByRole("button", { name: "Campaign, 2 files" })).toBeInTheDocument()
    expect(within(navigation).getByRole("button", { name: "General" })).toBeInTheDocument()
  })

  it("reorders General relative to a tile and keeps the files already loaded by Show more", async () => {
    const requests = captureRequests()
    let files = Array.from({ length: LIBRARY_PAGE_SIZE + 1 }, (_, index) =>
      asset({ id: `file-${index}`, file_name: `photo-${index}.jpg` }))
    libraryReturns((url) => {
      const offset = Number(url.searchParams.get("offset") ?? 0)
      const limit = Number(url.searchParams.get("limit"))
      return page(files.slice(offset, offset + limit), files.length)
    })
    server.use(http.post(api("/api/media-library/reorder"), () => {
      files = [...files.slice(-1), ...files.slice(0, -1)]
      return new HttpResponse(null, { status: 204 })
    }))

    const user = userEvent.setup()
    renderRoute()
    // Found by text: a look by role reads every tile of the page.
    await user.click(await screen.findByText("Show more"))
    const grid = screen.getByTestId("media-library-grid")
    const last = (await within(grid).findByText(`photo-${LIBRARY_PAGE_SIZE}.jpg`)).closest("button")!
    const first = within(grid).getAllByRole("listitem")[0]
    const dataTransfer = { setData: vi.fn(), setDragImage: vi.fn(), types: [LIBRARY_DRAG_TYPE] }
    fireEvent.dragStart(last, { dataTransfer })
    const over = createEvent.dragOver(first, { dataTransfer })
    Object.defineProperty(over, "clientX", { value: -5 })
    fireEvent(first, over)
    expect(first).toHaveAttribute("data-drop-placement", "before")
    const drop = createEvent.drop(first, { dataTransfer })
    Object.defineProperty(drop, "clientX", { value: -5 })
    fireEvent(first, drop)

    await waitFor(() => expect(within(grid).getAllByRole("listitem")[0]).toHaveTextContent(`photo-${LIBRARY_PAGE_SIZE}.jpg`))
    expect(within(grid).getAllByRole("listitem")).toHaveLength(LIBRARY_PAGE_SIZE + 1)
    expect((await requests.matching("/api/media-library/reorder"))[0]?.jsonBody).toEqual({
      asset_ids: [`file-${LIBRARY_PAGE_SIZE}`], folder_id: null, anchor_id: "file-0", placement: "before",
    })
    expect(screen.queryByTestId("library-drag-preview")).not.toBeInTheDocument()
  })

  it("offers reordering from the selection menu and retains new searches while it saves", async () => {
    const requests = captureRequests()
    const files = [asset({ file_name: "cover.jpg" }), asset({ id: "a2", file_name: "final.jpg" })]
    libraryReturns((url) => page(url.searchParams.get("q") ? [files[1]] : files))
    let saved: () => void = () => undefined
    server.use(http.post(api("/api/media-library/reorder"), async () => {
      await new Promise<void>((resolve) => { saved = resolve })
      return new HttpResponse(null, { status: 204 })
    }))
    const user = userEvent.setup()
    renderRoute()
    await user.click(await screen.findByRole("checkbox", { name: "Select final.jpg" }))
    await user.click(screen.getByRole("button", { name: "Move selected (1)" }))
    expect(screen.getByRole("menuitem", { name: "Move later" })).toHaveAttribute("data-disabled")
    await user.click(screen.getByRole("menuitem", { name: "Move earlier" }))
    await waitFor(async () => expect((await requests.matching("/api/media-library/reorder"))[0]?.jsonBody).toEqual({
      asset_ids: ["a2"], folder_id: null, anchor_id: "a1", placement: "before",
    }))
    const search = screen.getByRole("textbox", { name: "Search by file name" })
    await user.type(search, "final")
    expect(screen.getByText("Clear search to reorder files.")).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText("cover.jpg")).not.toBeInTheDocument())
    const previousReads = await requests.count(/^\/api\/media-library$/)
    saved()
    await waitFor(async () => {
      const reads = await requests.matching(/^\/api\/media-library$/)
      expect(reads.length).toBeGreaterThan(previousReads)
      expect(reads.at(-1)?.searchParams.q).toBe("final")
    })
    expect(search).toHaveValue("final")
    expect(screen.getByRole("button", { name: /^final\.jpg/ })).toHaveAttribute("draggable", "false")
  })

  it("copies the picked files onto the post in the order picked", async () => {
    libraryReturns(page([asset({ id: "a1", file_name: "one.jpg" }), asset({ id: "a2", file_name: "two.jpg" })]))
    const requests = captureRequests()
    server.use(
      http.post(api("/api/posts/p1/media/from-library"), async ({ request }) => {
        const body = (await request.json()) as { asset_id: string }
        return HttpResponse.json({ id: `m-${body.asset_id}`, asset_id: body.asset_id })
      }),
    )
    const user = userEvent.setup()
    const { onAttached, onOpenChange } = renderDialog({ part: 2 })

    await user.click(await screen.findByRole("button", { name: /^two\.jpg/ }))
    await user.click(screen.getByRole("button", { name: /^one\.jpg/ }))
    expect(screen.getByText("2 of 4 picked")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Add 2 files" }))

    await waitFor(() => expect(onAttached).toHaveBeenCalledTimes(1))
    const posts = await requests.matching("/api/posts/p1/media/from-library")
    expect(posts.map((r) => r.jsonBody)).toEqual([
      { asset_id: "a2", part: 2 },
      { asset_id: "a1", part: 2 },
    ])
    expect(onAttached.mock.calls[0][0].map((m: { id: string }) => m.id)).toEqual(["m-a2", "m-a1"])
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it("with no post yet, makes it only when a file is attached — opening and closing makes nothing", async () => {
    libraryReturns(page([asset({ id: "a1", file_name: "one.jpg" })]))
    server.use(
      http.post(api("/api/posts/p9/media/from-library"), async ({ request }) => {
        const body = (await request.json()) as { asset_id: string }
        return HttpResponse.json({ id: `m-${body.asset_id}`, asset_id: body.asset_id })
      }),
    )
    const ensurePostId = vi.fn(async () => "p9")
    const user = userEvent.setup()
    const { onAttached } = renderDialog({ postId: null, ensurePostId })

    await user.click(await screen.findByRole("button", { name: /^one\.jpg/ }))
    expect(ensurePostId).not.toHaveBeenCalled()
    await user.click(screen.getByRole("button", { name: "Add 1 file" }))

    await waitFor(() => expect(onAttached).toHaveBeenCalledTimes(1))
    expect(ensurePostId).toHaveBeenCalledTimes(1)
    expect(onAttached.mock.calls[0][0].map((m: { id: string }) => m.id)).toEqual(["m-a1"])
  })

  it("drops the files that made it from the pick when a later one fails, so a retry adds only the rest, and counts this post on their tiles", async () => {
    let attachedA1 = false
    libraryReturns(() => page([
      asset({ id: "a1", file_name: "one.jpg", used_in_posts: attachedA1 ? 1 : 0 }),
      asset({ id: "a2", file_name: "two.jpg" }),
    ]))
    const requests = captureRequests()
    let failB = true
    server.use(
      http.post(api("/api/posts/p1/media/from-library"), async ({ request }) => {
        const body = (await request.json()) as { asset_id: string }
        if (body.asset_id === "a2" && failB) {
          failB = false
          return HttpResponse.json({ detail: "boom" }, { status: 500 })
        }
        attachedA1 = true
        return HttpResponse.json({ id: `m-${body.asset_id}`, asset_id: body.asset_id })
      }),
    )
    const user = userEvent.setup()
    const { onAttached } = renderDialog()

    await user.click(await screen.findByRole("button", { name: /^one\.jpg/ }))
    await user.click(screen.getByRole("button", { name: /^two\.jpg/ }))
    expect(screen.queryByText("in 1 post", { exact: false })).not.toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Add 2 files" }))
    await waitFor(() => expect(onAttached).toHaveBeenCalledTimes(1))
    expect(onAttached.mock.calls[0][0].map((m: { id: string }) => m.id)).toEqual(["m-a1"])
    expect(screen.getByRole("button", { name: /^one\.jpg/ })).toHaveAttribute("aria-pressed", "false")
    expect(screen.getByRole("button", { name: /^two\.jpg/ })).toHaveAttribute("aria-pressed", "true")
    expect(await screen.findByText("in 1 post", { exact: false })).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Add 1 file" }))
    await waitFor(() => expect(onAttached).toHaveBeenCalledTimes(2))
    const posts = await requests.matching("/api/posts/p1/media/from-library")
    expect(posts.map((r) => (r.jsonBody as { asset_id: string }).asset_id)).toEqual(["a1", "a2", "a2"])
  })

  it("pick-only (the chat): hands over the picked images in order, copies nothing onto a post, refuses a video", async () => {
    libraryReturns(page([
      asset({ id: "a1", file_name: "one.jpg" }),
      asset({ id: "v1", file_name: "clip.mp4", media_type: "video", mime_type: "video/mp4" }),
      asset({ id: "a2", file_name: "two.jpg" }),
    ]))
    const requests = captureRequests()
    const onPicked = vi.fn()
    const user = userEvent.setup()
    const { onOpenChange } = renderDialog({ postId: null, onPicked, maxSelect: 3 })

    await user.click(await screen.findByRole("button", { name: /^two\.jpg/ }))
    // A picker, not the library's page: no file can be deleted from here.
    expect(screen.queryByRole("button", { name: /^Delete .* from your library$/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: /^clip\.mp4/ }))
    expect(screen.getByRole("button", { name: /^clip\.mp4/ })).toHaveAttribute("aria-pressed", "false")
    await user.click(screen.getByRole("button", { name: /^one\.jpg/ }))
    expect(screen.getByText("2 of 3 picked")).toBeInTheDocument()
    expect(screen.getByTestId("library-file-input")).toHaveAttribute("accept", "image/jpeg,image/png,image/webp,image/gif")
    await user.click(screen.getByRole("button", { name: "Add 2 files" }))

    expect(onPicked.mock.calls[0][0].map((a: MediaAsset) => a.id)).toEqual(["a2", "a1"])
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect((await requests.matching("/api/posts")).filter((r) => r.method === "POST")).toHaveLength(0)
  })

  it("stops picking at the part's free places", async () => {
    libraryReturns(page([asset({ id: "a1", file_name: "one.jpg" }), asset({ id: "a2", file_name: "two.jpg" })]))
    const user = userEvent.setup()
    renderDialog({ maxSelect: 1 })

    await user.click(await screen.findByRole("button", { name: /^one\.jpg/ }))
    await user.click(screen.getByRole("button", { name: /^two\.jpg/ }))
    expect(screen.getByRole("button", { name: /^two\.jpg/ })).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByRole("button", { name: /^one\.jpg/ })).toHaveAttribute("aria-pressed", "false")
  })

  it("Shift+click in the picker picks the range up to the free places and says how many were left out", async () => {
    const names = ["one", "two", "three", "four", "five"]
    libraryReturns(page(names.map((name, i) => asset({ id: `a${i + 1}`, file_name: `${name}.jpg` }))))
    const user = userEvent.setup()
    const info = vi.spyOn(toast, "info")
    renderDialog({ maxSelect: 3 })

    await user.click(await screen.findByRole("button", { name: /^one\.jpg/ }))
    await user.keyboard("{Shift>}")
    await user.click(screen.getByRole("button", { name: /^five\.jpg/ }))
    await user.keyboard("{/Shift}")
    expect(names.filter((name) => screen.getByRole("button", { name: new RegExp(`^${name}\\.jpg`) }).getAttribute("aria-pressed") === "true"))
      .toEqual(["one", "two", "three"])
    expect(screen.getByText("3 of 3 picked")).toBeInTheDocument()
    expect(info).toHaveBeenCalledWith("2 files weren't picked: this post has no room for more.")
    info.mockRestore()
  })

  it("asks before deleting a file no post holds; keeping it sends nothing", async () => {
    libraryReturns(page([asset()]))
    const requests = captureRequests()
    server.use(
      http.post(api("/api/media-library/delete"), () => HttpResponse.json({ deleted: ["a1"], in_use: [], failed: [] })),
    )
    const user = userEvent.setup()
    renderDialog()

    await user.click(await screen.findByRole("button", { name: "Delete beach.jpg from your library" }))
    const ask = await screen.findByTestId("library-delete-dialog")
    expect(within(ask).getByText("Delete beach.jpg?")).toBeInTheDocument()
    expect(within(ask).getByText("This can't be undone.")).toBeInTheDocument()
    await user.click(within(ask).getByRole("button", { name: "Keep it" }))
    expect(screen.getByText("beach.jpg")).toBeInTheDocument()
    expect(await requests.matching(/^\/api\/media-library\/delete$/)).toHaveLength(0)

    await user.click(screen.getByRole("button", { name: "Delete beach.jpg from your library" }))
    await user.click(within(await screen.findByTestId("library-delete-dialog")).getByRole("button", { name: "Delete" }))
    await waitFor(() => expect(screen.queryByText("beach.jpg")).not.toBeInTheDocument())
    expect((await requests.matching(/^\/api\/media-library\/delete$/)).map((r) => r.jsonBody)).toEqual([{ asset_ids: ["a1"], force: false }])
  })

  it("says a file is in posts before deleting it, then deletes it with force", async () => {
    libraryReturns(page([asset({ used_in_posts: 2 })]))
    const requests = captureRequests()
    server.use(
      http.post(api("/api/media-library/delete"), () => HttpResponse.json({ deleted: ["a1"], in_use: [], failed: [] })),
    )
    const user = userEvent.setup()
    renderDialog()

    await user.click(await screen.findByRole("button", { name: "Delete beach.jpg from your library" }))
    expect(await screen.findByText(/It is in 2 posts\./)).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Delete from library" }))

    await waitFor(() => expect(screen.queryByText("beach.jpg")).not.toBeInTheDocument())
    expect((await requests.matching(/^\/api\/media-library\/delete$/)).map((r) => r.jsonBody)).toEqual([{ asset_ids: ["a1"], force: true }])
    expect(screen.getByText("Your library is empty")).toBeInTheDocument()
  })

  it("names the element a file is in, then deletes it with force", async () => {
    libraryReturns(page([asset()]))
    const requests = captureRequests()
    server.use(
      http.post(api("/api/media-library/delete/preview"), () =>
        HttpResponse.json({ files: 1, bytes: 10, posts: [], chats: [], elements: [{ id: "b1", name: "Logo" }] })),
      http.post(api("/api/media-library/delete"), () => HttpResponse.json({ deleted: ["a1"], in_use: [], failed: [] })),
    )
    const user = userEvent.setup()
    renderDialog()

    await user.click(await screen.findByRole("button", { name: "Delete beach.jpg from your library" }))
    const ask = await screen.findByTestId("library-delete-dialog")
    expect(await within(ask).findByRole("link", { name: "Logo" })).toHaveAttribute("href", "/settings/elements?edit=b1")
    expect(within(ask).getByText("Deleting also removes it from your elements.")).toBeInTheDocument()
    await user.click(within(ask).getByRole("button", { name: "Delete from library" }))

    await waitFor(() => expect(screen.queryByText("beach.jpg")).not.toBeInTheDocument())
    expect((await requests.matching(/^\/api\/media-library\/delete$/)).map((r) => r.jsonBody)).toEqual([{ asset_ids: ["a1"], force: true }])
  })

  it("asks again about a file an element took meanwhile, with no post", async () => {
    libraryReturns(page([asset()]))
    server.use(
      http.post(api("/api/media-library/delete"), () =>
        HttpResponse.json({ deleted: [], in_use: [{ id: "a1", post_ids: [], elements: [{ id: "b1", name: "Logo" }] }], failed: [] })),
    )
    const user = userEvent.setup()
    renderDialog()

    await user.click(await screen.findByRole("button", { name: "Delete beach.jpg from your library" }))
    await user.click(within(await screen.findByTestId("library-delete-dialog")).getByRole("button", { name: "Delete" }))
    expect(await screen.findByText("This file is in your elements")).toBeInTheDocument()
    expect(screen.queryByText(/It is in 0 posts/)).not.toBeInTheDocument()
  })

  it("the selection's actions come after the grid, so the first tick moves no tile", async () => {
    libraryReturns(page([asset({ id: "a1", file_name: "one.jpg" })]))
    const user = userEvent.setup()
    renderRoute()

    await user.click(await screen.findByRole("checkbox", { name: "Select one.jpg" }))
    const bar = screen.getByTestId("library-selection-bar")
    expect(screen.getByTestId("media-library-grid").compareDocumentPosition(bar)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    // A phone shows the icons alone: the names stay.
    await user.click(within(bar).getByRole("button", { name: "Clear selection" }))
    expect(screen.queryByTestId("library-selection-bar")).not.toBeInTheDocument()
  })

  it("a file already deleted elsewhere (not_found) leaves the page like a deleted one", async () => {
    libraryReturns(page([asset({ id: "a1", file_name: "one.jpg" }), asset({ id: "a2", file_name: "two.jpg" })]))
    server.use(
      http.post(api("/api/media-library/delete"), () =>
        HttpResponse.json({ deleted: ["a1"], in_use: [], failed: [], not_found: ["a2"] })),
    )
    const user = userEvent.setup()
    renderRoute()

    await user.click(await screen.findByRole("checkbox", { name: "Select one.jpg" }))
    await user.click(screen.getByRole("checkbox", { name: "Select two.jpg" }))
    await user.click(screen.getByRole("button", { name: "Delete selected (2)" }))
    await user.click(within(await screen.findByTestId("library-delete-dialog")).getByRole("button", { name: "Delete" }))

    expect(await screen.findByText("Your library is empty")).toBeInTheDocument()
    expect(screen.queryByRole("checkbox", { name: "Select two.jpg" })).not.toBeInTheDocument()
  })

  it("deletes the ticked files at once on the page, naming the ones in posts", async () => {
    libraryReturns(page([
      asset({ id: "a1", file_name: "one.jpg" }),
      asset({ id: "a2", file_name: "two.jpg", used_in_posts: 3 }),
    ]))
    const requests = captureRequests()
    server.use(
      http.post(api("/api/media-library/delete"), async ({ request }) => {
        const body = (await request.json()) as { asset_ids: string[] }
        return HttpResponse.json({ deleted: body.asset_ids, in_use: [], failed: [] })
      }),
    )
    const user = userEvent.setup()
    renderRoute()

    await user.click(await screen.findByRole("checkbox", { name: "Select one.jpg" }))
    await user.click(screen.getByRole("checkbox", { name: "Select two.jpg" }))
    await user.click(screen.getByRole("button", { name: "Delete selected (2)" }))

    const ask = await screen.findByTestId("library-delete-dialog")
    expect(within(ask).getByText("Delete 2 files?")).toBeInTheDocument()
    expect(within(ask).getByText(/1 file is in posts\./)).toBeInTheDocument()
    const named = within(ask).getByTestId("library-delete-in-use")
    expect(within(named).getByText("two.jpg")).toBeInTheDocument()
    expect(within(named).getByText("in 3 posts")).toBeInTheDocument()
    await user.click(within(ask).getByRole("button", { name: "Delete from library" }))

    expect(await screen.findByText("Your library is empty")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /Delete selected/ })).not.toBeInTheDocument()
    expect((await requests.matching(/^\/api\/media-library\/delete$/)).map((r) => r.jsonBody)).toEqual([
      { asset_ids: ["a1", "a2"], force: true },
    ])
  })

  it("Shift+click ticks every file between the anchor and it, re-ranges, and Cmd+click toggles one", async () => {
    const names = ["one", "two", "three", "four", "five", "six"]
    libraryReturns(page(names.map((name, i) => asset({ id: `a${i + 1}`, file_name: `${name}.jpg` }))))
    const requests = captureRequests()
    server.use(
      http.post(api("/api/media-library/delete"), async ({ request }) => {
        const body = (await request.json()) as { asset_ids: string[] }
        return HttpResponse.json({ deleted: body.asset_ids, in_use: [], failed: [] })
      }),
    )
    const user = userEvent.setup()
    renderRoute()
    const ticked = () => names.filter((name) => screen.getByRole("checkbox", { name: `Select ${name}.jpg` }).getAttribute("data-state") === "checked")
    const tile = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}\\.jpg`) })

    await user.click(await screen.findByRole("checkbox", { name: "Select two.jpg" }))
    await user.keyboard("{Shift>}")
    await user.click(tile("five"))
    await user.keyboard("{/Shift}")
    expect(ticked()).toEqual(["two", "three", "four", "five"])
    // A Shift+click opens no preview.
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()

    // Again from the same anchor, backward: the last range is replaced.
    await user.keyboard("{Shift>}")
    await user.click(screen.getByRole("checkbox", { name: "Select one.jpg" }))
    await user.keyboard("{/Shift}")
    expect(ticked()).toEqual(["one", "two"])

    await user.keyboard("{Meta>}")
    await user.click(tile("six"))
    await user.keyboard("{/Meta}")
    expect(ticked()).toEqual(["one", "two", "six"])
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Delete selected (3)" }))
    await user.click(within(await screen.findByTestId("library-delete-dialog")).getByRole("button", { name: "Delete" }))
    await waitFor(() => expect(screen.queryByRole("checkbox", { name: "Select one.jpg" })).not.toBeInTheDocument())
    expect((await requests.matching(/^\/api\/media-library\/delete$/)).map((r) => (r.jsonBody as { asset_ids: string[] }).asset_ids)).toEqual([
      ["a2", "a1", "a6"],
    ])
  })

  it("asks again for a file it did not know is in posts, and keeps a file storage refused with a retry", async () => {
    libraryReturns(page([
      asset({ id: "a1", file_name: "one.jpg" }),
      asset({ id: "a2", file_name: "two.jpg" }),
      asset({ id: "a3", file_name: "three.jpg" }),
    ]))
    const requests = captureRequests()
    let calls = 0
    server.use(
      http.post(api("/api/media-library/delete"), async ({ request }) => {
        const body = (await request.json()) as { asset_ids: string[] }
        calls += 1
        if (calls === 1) return HttpResponse.json({ deleted: ["a3"], in_use: [{ id: "a2", post_ids: ["p7"] }], failed: ["a1"] })
        return HttpResponse.json({ deleted: body.asset_ids, in_use: [], failed: [] })
      }),
    )
    const user = userEvent.setup()
    renderRoute()

    for (const name of ["one.jpg", "two.jpg", "three.jpg"]) {
      await user.click(await screen.findByRole("checkbox", { name: `Select ${name}` }))
    }
    await user.click(screen.getByRole("button", { name: "Delete selected (3)" }))
    await user.click(within(await screen.findByTestId("library-delete-dialog")).getByRole("button", { name: "Delete" }))

    await waitFor(() => expect(screen.queryByText("three.jpg")).not.toBeInTheDocument())
    const ask = await screen.findByTestId("library-delete-dialog")
    expect(within(ask).getByText("This file is in posts")).toBeInTheDocument()
    expect(within(ask).getByText(/It is in 1 post\./)).toBeInTheDocument()
    await user.click(within(ask).getByRole("button", { name: "Delete from library" }))
    await waitFor(() => expect(screen.queryByText("two.jpg")).not.toBeInTheDocument())

    // one.jpg: storage refused it. It stays, marked, and a retry needs no new confirm.
    expect(screen.getByText("one.jpg")).toBeInTheDocument()
    expect(screen.getByText("Not deleted")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Try deleting one.jpg again" }))
    await waitFor(() => expect(screen.queryByText("one.jpg")).not.toBeInTheDocument())

    expect((await requests.matching(/^\/api\/media-library\/delete$/)).map((r) => r.jsonBody)).toEqual([
      { asset_ids: ["a1", "a2", "a3"], force: false },
      { asset_ids: ["a2"], force: true },
      { asset_ids: ["a1"], force: false },
    ])
  })

  it("edits a file's alt text, the posts it is in kept, and offers its download from the preview", async () => {
    const posts = [{ id: "p1", status: "draft", excerpt: "Hello", date: null, accounts: [] }]
    libraryReturns(page([asset({ used_in_posts: 1, posts: posts as MediaAsset["posts"] })]))
    const requests = captureRequests()
    server.use(
      http.patch(api("/api/media-library/a1"), async ({ request }) => {
        const body = (await request.json()) as { alt_text: string | null }
        // The file's own record names no posts: only the list does.
        return HttpResponse.json(asset({ alt_text: body.alt_text, used_in_posts: 1, posts: [] }))
      }),
    )
    const user = userEvent.setup()
    renderRoute()

    await user.click(within(await screen.findByTestId("media-library-grid")).getByRole("button", { pressed: false }))
    const preview = await screen.findByTestId("media-preview-dialog")
    // Download saves the stored file under its name (a link to another origin would only open it).
    server.use(http.get("https://cdn.test/u/library/a1.jpg", () => new HttpResponse("bytes")))
    const saved: string[] = []
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) { saved.push(this.download) })
    URL.createObjectURL = vi.fn(() => "blob:saved")
    URL.revokeObjectURL = vi.fn()
    await user.click(within(preview).getByRole("button", { name: "Download" }))
    await waitFor(() => expect(saved).toEqual([asset().file_name]))
    click.mockRestore()
    // The field opens on Add, and closes onto the saved words.
    expect(within(preview).queryByRole("textbox", { name: "Alt text" })).toBeNull()
    await user.click(within(preview).getByTestId("media-preview-alt-edit"))
    await user.type(within(preview).getByRole("textbox", { name: "Alt text" }), "A beach at dusk")
    await user.click(within(preview).getByRole("button", { name: "Save alt text" }))

    expect(await within(preview).findByTestId("media-preview-alt-text")).toHaveTextContent("A beach at dusk")
    expect(within(preview).queryByRole("textbox", { name: "Alt text" })).toBeNull()
    expect((await requests.matching("/api/media-library/a1")).filter((r) => r.method === "PATCH").map((r) => r.jsonBody)).toEqual([{ alt_text: "A beach at dusk" }])
    await user.keyboard("{Escape}")
    expect(await screen.findByRole("button", { name: "Open the post with beach.jpg" })).toBeInTheDocument()
  })

  it("renames a folder from its menu; a sibling of that name keeps the dialog open with the reason", async () => {
    const requests = captureRequests()
    libraryReturns(page([]))
    let clash = true
    server.use(
      http.get(api("/api/media-library/folders"), () => HttpResponse.json([
        { id: "folder1", parent_id: null, name: "Campaign" }, { id: "folder2", parent_id: null, name: "Drafts" },
      ])),
      http.patch(api("/api/media-library/folders/folder1"), () => (clash
        ? HttpResponse.json({ detail: "A folder with that name already exists here.", code: "media_folder_exists" }, { status: 409 })
        : HttpResponse.json({ id: "folder1", parent_id: null, name: "Launch" }))),
    )
    const user = userEvent.setup()
    renderRoute()

    await user.click(await screen.findByRole("button", { name: "Folder actions for Campaign" }))
    await user.click(screen.getByRole("menuitem", { name: "Rename" }))
    const dialog = await screen.findByRole("dialog", { name: "Rename folder" })
    const name = within(dialog).getByRole("textbox", { name: "Folder name" })
    expect(name).toHaveValue("Campaign")
    await user.clear(name)
    await user.type(name, "drafts")
    await user.click(within(dialog).getByRole("button", { name: "Save name" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(/^A folder with that name already exists here\.$/)

    clash = false
    await user.clear(name)
    await user.type(name, "Launch")
    await user.click(within(dialog).getByRole("button", { name: "Save name" }))

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Rename folder" })).not.toBeInTheDocument())
    const folders = screen.getByRole("navigation", { name: "Folders" })
    expect(within(folders).getByRole("button", { name: "Launch" })).toBeInTheDocument()
    expect(within(folders).queryByRole("button", { name: "Campaign" })).not.toBeInTheDocument()
    expect((await requests.matching("/api/media-library/folders/folder1")).map((r) => r.jsonBody)).toEqual([
      { name: "drafts" }, { name: "Launch" },
    ])
  })

  it("deletes a folder after saying its files move to General; from inside it the page goes to General", async () => {
    const requests = captureRequests()
    libraryReturns(page([]))
    server.use(
      http.get(api("/api/media-library/folders"), () => HttpResponse.json([
        { id: "folder1", parent_id: null, name: "Campaign" },
        { id: "folder2", parent_id: "folder1", name: "Final" },
        { id: "folder3", parent_id: null, name: "Other" },
      ])),
      http.delete(api("/api/media-library/folders/folder1"), () => new HttpResponse(null, { status: 204 })),
    )
    const user = userEvent.setup()
    renderRoute()
    const folders = screen.getByRole("navigation", { name: "Folders" })
    await user.click(await within(folders).findByRole("button", { name: "Final" }))
    expect(within(folders).getByRole("button", { name: "Final" })).toHaveAttribute("aria-current", "true")

    await user.click(screen.getByRole("button", { name: "Folder actions for Campaign" }))
    await user.click(screen.getByRole("menuitem", { name: "Delete" }))
    const confirm = await screen.findByTestId("library-delete-folder-dialog")
    expect(within(confirm).getByRole("heading")).toHaveTextContent(/^Delete Campaign\?$/)
    expect(confirm).toHaveTextContent("The folder inside it is deleted too. Every file in them moves to General; no file is deleted.")
    await user.click(within(confirm).getByRole("button", { name: "Cancel" }))
    expect(await requests.count("/api/media-library/folders/folder1")).toBe(0)

    await user.click(screen.getByRole("button", { name: "Folder actions for Campaign" }))
    await user.click(screen.getByRole("menuitem", { name: "Delete" }))
    await user.click(within(await screen.findByTestId("library-delete-folder-dialog")).getByRole("button", { name: "Delete folder" }))

    await waitFor(() => expect(within(folders).queryByRole("button", { name: "Campaign" })).not.toBeInTheDocument())
    expect(within(folders).queryByRole("button", { name: "Final" })).not.toBeInTheDocument()
    expect(within(folders).getByRole("button", { name: "Other" })).toBeInTheDocument()
    expect(within(folders).getByRole("button", { name: "General" })).toHaveAttribute("aria-current", "true")
    expect((await requests.matching("/api/media-library/folders/folder1")).map((r) => r.method)).toEqual(["DELETE"])
    await waitFor(async () => expect((await requests.matching(/^\/api\/media-library$/)).at(-1)?.searchParams.folder).toBe("root"))
  })

  it("offers folder edits in the post picker but never in the chat's pick-only library", async () => {
    libraryReturns(page([]))
    server.use(http.get(api("/api/media-library/folders"), () => HttpResponse.json([{ id: "folder1", parent_id: null, name: "Campaign" }])))
    const { unmount } = renderWith(<MediaLibraryDialog open postId="p1" />, { auth: true })
    expect(await screen.findByRole("button", { name: "Folder actions for Campaign" })).toBeInTheDocument()
    unmount()

    renderWith(<MediaLibraryDialog open onPicked={vi.fn()} />, { auth: true })
    expect(await screen.findByRole("button", { name: "Campaign" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Folder actions for Campaign" })).not.toBeInTheDocument()
  })

  it("shows the empty library and a failed load with a retry", async () => {
    let fail = true
    server.use(
      http.get(api("/api/media-library"), () =>
        fail ? HttpResponse.json({ detail: "boom" }, { status: 500 }) : HttpResponse.json(page([])),
      ),
    )
    const user = userEvent.setup()
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    renderDialog()

    expect(await screen.findByText("Couldn't load your library")).toBeInTheDocument()
    fail = false
    await user.click(screen.getByRole("button", { name: "Try again" }))
    expect(await screen.findByText("Your library is empty")).toBeInTheDocument()
  })

  it("says a filter that failed over the files still shown, adds nothing to them, and loads it on Try again", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    let fail = true
    const files = Array.from({ length: LIBRARY_PAGE_SIZE + 1 }, (_, index) => asset({ id: `file-${index}`, file_name: `photo-${index}.jpg` }))
    server.use(http.get(api("/api/media-library"), ({ request }) => {
      if (!new URL(request.url).searchParams.getAll("source").length) return HttpResponse.json(page(files.slice(0, LIBRARY_PAGE_SIZE), files.length))
      return fail ? HttpResponse.json({ detail: "boom" }, { status: 500 }) : HttpResponse.json(page([asset({ id: "ai", file_name: "drawn.jpg" })]))
    }))
    const user = userEvent.setup()
    renderDialog()
    expect(await screen.findByText("Show more")).toBeInTheDocument()

    await user.click(screen.getByTestId("library-filters-button"))
    await user.click(within(await screen.findByTestId("library-filters")).getByRole("button", { name: "AI-generated" }))
    await user.keyboard("{Escape}")
    const failed = await screen.findByRole("alert")
    expect(failed).toHaveTextContent("Couldn't load your library")
    expect(screen.queryByText("Show more")).not.toBeInTheDocument()

    fail = false
    await user.click(within(failed).getByRole("button", { name: "Try again" }))
    expect(await screen.findByText("drawn.jpg")).toBeInTheDocument()
    expect(screen.queryByText("photo-0.jpg")).not.toBeInTheDocument()
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
  })

  it("brings the page Show more could not load on Try again", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    let fail = true
    const files = Array.from({ length: LIBRARY_PAGE_SIZE + 1 }, (_, index) => asset({ id: `file-${index}`, file_name: `photo-${index}.jpg` }))
    server.use(http.get(api("/api/media-library"), ({ request }) => {
      const url = new URL(request.url)
      const offset = Number(url.searchParams.get("offset") ?? 0)
      if (fail && offset > 0) return HttpResponse.json({ detail: "boom" }, { status: 500 })
      return HttpResponse.json(page(files.slice(offset, offset + Number(url.searchParams.get("limit"))), files.length))
    }))
    const user = userEvent.setup()
    renderDialog()
    await user.click(await screen.findByText("Show more"))
    const failed = await screen.findByRole("alert")
    const grid = screen.getByTestId("media-library-grid")
    expect(within(grid).getAllByRole("listitem")).toHaveLength(LIBRARY_PAGE_SIZE)

    fail = false
    await user.click(within(failed).getByRole("button", { name: "Try again" }))
    await waitFor(() => expect(within(grid).getAllByRole("listitem")).toHaveLength(LIBRARY_PAGE_SIZE + 1))
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
  })

})

describe("renaming a file", () => {
  it("changes the name from the tile, the extension fixed beside the field, and keeps the file's posts", async () => {
    const posts = [{ id: "p1", status: "draft", excerpt: "Hello", date: null, accounts: [] }]
    libraryReturns(page([asset({ file_name: "IMG_1.jpg", used_in_posts: 1, posts: posts as MediaAsset["posts"] })]))
    const sent = vi.fn()
    server.use(http.patch(api("/api/media-library/:id"), async ({ request }) => {
      sent(await request.json())
      return HttpResponse.json(asset({ file_name: "Beach day.jpg", used_in_posts: 1, posts: [] }))
    }))
    const user = userEvent.setup()
    renderWith(<MediaLibraryDialog open inline />, { auth: true })
    await user.click(await screen.findByRole("button", { name: "More actions for IMG_1.jpg" }))
    await user.click(await screen.findByRole("menuitem", { name: "Rename" }))
    const dialog = await screen.findByRole("dialog", { name: "Rename file" })
    const field = within(dialog).getByRole("textbox", { name: "File name" })
    expect(field).toHaveValue("IMG_1")
    expect(within(dialog).getByTestId("rename-file-extension")).toHaveTextContent(".jpg")
    await user.clear(field)
    await user.click(within(dialog).getByRole("button", { name: "Save name" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Enter a file name.")
    await user.type(field, "Beach day{Enter}")
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Rename file" })).toBeNull())
    expect(sent).toHaveBeenCalledWith({ file_name: "Beach day" })
    // The focus goes back to the button whose menu opened the window.
    await waitFor(() => expect(screen.getByRole("button", { name: "More actions for Beach day.jpg" })).toHaveFocus())
    expect(screen.getByRole("button", { name: "Open the post with Beach day.jpg" })).toBeInTheDocument()
  })
})
