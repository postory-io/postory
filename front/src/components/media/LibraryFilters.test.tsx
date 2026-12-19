/** The gallery's filters, sort and tile chips — what the list asks for, what a tile
 * says about its posts and where its chip leads, remembered per user and surface. */
import { afterEach, describe, expect, it } from "vitest"
import { http, HttpResponse } from "msw"

import type { MediaAsset, MediaAssetPost, MediaLibraryPage } from "@/services/mediaLibrary"
import { postsListPostUrl } from "@/lib/postsListUrl"
import { makeUser } from "@/test/factories/user"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { screen, userEvent, waitFor, within } from "@/test/render"
import { renderWith } from "@/test/render/providers"
import { mockRouter } from "@/test/setup"

import { MediaLibraryDialog } from "./MediaLibraryDialog"

const post = (over: Partial<MediaAssetPost>): MediaAssetPost => ({
  id: "p-draft", status: "draft", date: "2026-11-20T10:00:00Z", excerpt: "Glaze test for the new mug line", accounts: [], ...over,
})

function asset(over: Partial<MediaAsset> = {}): MediaAsset {
  return {
    id: "a1", url: "https://cdn.test/u/library/a1.jpg", media_type: "image", mime_type: "image/jpeg", file_size: 2048,
    file_name: "mug.jpg", width: 800, height: 600, duration_seconds: null, alt_text: null,
    created_at: "2026-11-14T10:30:00Z", last_used_at: null, used_in_posts: 0, posts: [], source: "upload", ...over,
  }
}

const page = (items: MediaAsset[]): MediaLibraryPage => ({
  items, total: items.length, usage: { files: items.length, bytes: 0, max_bytes: 200 * 1024 * 1024, over_limit: false },
})

const ACCOUNT = { id: "c-threads", platform: "threads", platform_username: "studio", platform_display_name: "Studio", platform_avatar_url: null }

function libraryReturns(body: (url: URL) => MediaLibraryPage) {
  server.use(
    http.get(api("/api/media-library"), ({ request }) => HttpResponse.json(body(new URL(request.url)))),
    http.get(api("/api/accounts"), () => HttpResponse.json({ connectors: [ACCOUNT] })),
  )
}

const USER = makeUser()
const renderPicker = () => renderWith(<MediaLibraryDialog open postId="p1" />, { auth: { user: USER } })
const renderPage = () => renderWith(<MediaLibraryDialog open inline />, { auth: { user: USER } })

afterEach(() => localStorage.clear())

describe("Library filters and sort", () => {
  it("asks the list for every filter at once, shows each as a removable chip, and says when none match", async () => {
    const requests = captureRequests()
    libraryReturns((url) => (url.searchParams.getAll("account_id").length ? page([]) : page([asset()])))
    const user = userEvent.setup()
    renderPicker()
    await screen.findByText("mug.jpg")

    await user.click(screen.getByTestId("library-filters-button"))
    const panel = await screen.findByTestId("library-filters")
    await user.click(within(panel).getByRole("button", { name: "Drafts" }))
    await user.click(within(panel).getByRole("button", { name: "Published" }))
    await user.click(within(panel).getByRole("button", { name: "AI-generated" }))
    await user.click(within(panel).getByRole("button", { name: /@studio/ }))

    await screen.findByText("No files match these filters")
    const last = new URL((await requests.matching(/^\/api\/media-library$/)).at(-1)!.url)
    expect(last.searchParams.getAll("used_in")).toEqual(["draft", "published"])
    expect(last.searchParams.getAll("source")).toEqual(["ai"])
    expect(last.searchParams.getAll("account_id")).toEqual(["c-threads"])
    expect(screen.getByRole("button", { name: "Filters, 4 on" })).toBeInTheDocument()

    await user.keyboard("{Escape}")
    await user.click(screen.getByRole("button", { name: "Remove filter @studio" }))
    expect(await screen.findByText("mug.jpg")).toBeInTheDocument()
    expect(within(screen.getByTestId("library-active-filters")).queryByText("@studio")).not.toBeInTheDocument()

    await user.click(screen.getByTestId("library-clear-filters"))
    await waitFor(() => expect(screen.queryByTestId("library-active-filters")).not.toBeInTheDocument())
    const cleared = new URL((await requests.matching(/^\/api\/media-library$/)).at(-1)!.url)
    expect([...cleared.searchParams.keys()].filter((key) => ["used_in", "source", "account_id", "type"].includes(key))).toEqual([])
  })

  it("filters by Audio and by From connectors, and shows an audio file as its own tile", async () => {
    const requests = captureRequests()
    const song = asset({ id: "a2", url: "https://cdn.test/u/library/a2.mp3", media_type: "audio", mime_type: "audio/mpeg", file_name: "theme.mp3",
      width: null, height: null, duration_seconds: 42, source: "connector" })
    libraryReturns(() => page([song]))
    const user = userEvent.setup()
    renderPage()
    const face = await screen.findByTestId("audio-tile-face")
    expect(face).toHaveTextContent("theme.mp3")
    expect(within(face).getByTestId("audio-duration")).toHaveTextContent(/^0:42$/)
    expect(screen.getByRole("button", { name: "Play theme.mp3" })).toBeInTheDocument()

    await user.click(screen.getByTestId("library-filters-button"))
    const panel = await screen.findByTestId("library-filters")
    await user.click(within(panel).getByRole("button", { name: "Audio" }))
    await user.click(within(panel).getByRole("button", { name: "From connectors" }))
    await waitFor(async () => {
      const last = new URL((await requests.matching(/^\/api\/media-library$/)).at(-1)!.url)
      expect(last.searchParams.get("type")).toBe("audio")
      expect(last.searchParams.getAll("source")).toEqual(["connector"])
    })
  })

  it("sorts on request and remembers the view per surface: the picker keeps its own", async () => {
    const requests = captureRequests()
    libraryReturns(() => page([asset(), asset({ id: "a2", file_name: "bowl.jpg" })]))
    const user = userEvent.setup()
    const first = renderPage()
    await screen.findByText("bowl.jpg")
    await user.click(screen.getByTestId("library-sort-button"))
    await user.click(await screen.findByRole("menuitemradio", { name: "Name" }))
    await waitFor(async () => expect((await requests.matching(/^\/api\/media-library$/)).at(-1)!.url).toContain("sort=name"))
    expect(await screen.findByText("Sort by Newest with no filters to reorder files.")).toBeInTheDocument()
    first.unmount()

    const again = renderPage()
    expect(await screen.findByRole("button", { name: "Sort: Name" })).toBeInTheDocument()
    await waitFor(async () => expect((await requests.matching(/^\/api\/media-library$/)).at(-1)!.url).toContain("sort=name"))
    again.unmount()

    renderPicker()
    expect(await screen.findByRole("button", { name: "Sort: Newest" })).toBeInTheDocument()
  })
})

describe("Tile chip", () => {
  it("marks an AI file and opens its one post on the right tab, without ticking the tile", async () => {
    libraryReturns(() => page([asset({ source: "ai", used_in_posts: 1, posts: [post({ id: "p-sched", status: "scheduled" })],
      ai: { model_id: "google/gemini-nano-banana-3", model_name: "Nano Banana 3" } })]))
    const user = userEvent.setup()
    renderPage()
    const chip = await screen.findByTestId("media-tile-chip")
    const ai = within(chip).getByTestId("media-tile-ai")
    expect(ai).toHaveTextContent(/^AI$/)
    // Its model on hover or focus; it never ticks the tile nor opens the preview.
    expect(ai).toHaveAccessibleName("AI-generated · Nano Banana 3")
    await user.hover(ai)
    expect(await screen.findByRole("tooltip")).toHaveTextContent("AI-generated · Nano Banana 3")
    await user.click(ai)
    expect(screen.getByRole("checkbox", { name: "Select mug.jpg" })).not.toBeChecked()
    expect(screen.queryByTestId("media-preview-dialog")).toBeNull()
    mockRouter.push.mockClear()
    await user.click(within(chip).getByRole("button", { name: "Open the post with mug.jpg" }))
    expect(mockRouter.push).toHaveBeenCalledWith(postsListPostUrl("p-sched", "scheduled"))
    expect(screen.getByRole("checkbox", { name: "Select mug.jpg" })).not.toBeChecked()
  })

  it("lists several posts as links, and in the picker only says how many", async () => {
    const posts = [post({}), post({ id: "p-pub", status: "published", excerpt: "Our autumn collection is live" })]
    libraryReturns(() => page([asset({ used_in_posts: 3, posts })]))
    const user = userEvent.setup()
    const view = renderPage()
    await user.click(await screen.findByRole("button", { name: "Posts with mug.jpg" }))
    const list = await screen.findByTestId("media-tile-posts")
    expect(within(list).getAllByTestId("media-tile-post-link").map((link) => link.getAttribute("href"))).toEqual([
      postsListPostUrl("p-draft", "drafts"), postsListPostUrl("p-pub", "published"),
    ])
    expect(within(list).getByText("and 1 more")).toBeInTheDocument()
    view.unmount()

    renderPicker()
    const chip = await screen.findByTestId("media-tile-chip")
    expect(chip).toHaveTextContent("in 3 posts")
    expect(within(chip).queryByRole("button")).not.toBeInTheDocument()
  })
})
