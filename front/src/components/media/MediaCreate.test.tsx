/**
 * The Media page's Create — a tile's lime "+", the selection's
 * "Create (N)" and the preview's Create — opens the manual composer here with
 * the files attached, or a new agent chat on Home with them in its composer.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/components/PublishTaskProvider", () => ({
  usePublishTask: () => ({
    dispatchPublish: vi.fn(async () => true),
    dispatchBatch: vi.fn(async () => true),
    activeCount: 0,
    activeConnectionIdsByPost: {},
  }),
  PublishTaskProvider: ({ children }: { children: React.ReactNode }) => children,
  PUBLISH_BATCH_FINISHED_EVENT: "postory:publish-batch-finished",
}))

import { http, HttpResponse } from "msw"
import { toast } from "sonner"

import LibraryRoute from "@/app/[lang]/(protected)/media-library/page"
import { SecondaryRailProvider, useSecondaryRailSlot } from "@/components/layout/SecondaryRail"
import { takeStartPhotos } from "@/components/start/startPhotos"
import type { MediaAsset } from "@/services/mediaLibrary"
import { backendPost, type WirePost } from "@/test/factories/backend"
import { makeXConnector } from "@/test/factories/connectors"
import { makeUser } from "@/test/factories/user"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { screen, userEvent, waitFor, within } from "@/test/render"
import { renderWith } from "@/test/render/providers"
import { mockRouter } from "@/test/setup"

function asset(id: string, extra: Partial<MediaAsset> = {}): MediaAsset {
  return {
    id, url: `https://cdn.test/u/library/${id}.jpg`, media_type: "image", mime_type: "image/jpeg",
    file_size: 2048, file_name: `${id}.jpg`, width: 800, height: 600, duration_seconds: null, alt_text: null,
    created_at: "2026-11-14T10:30:00Z", last_used_at: null, used_in_posts: 0, ...extra,
  }
}

let listReads = 0
function libraryHolds(items: MediaAsset[]) {
  server.use(http.get(api("/api/media-library"), () => {
    listReads += 1
    return HttpResponse.json({
      items, total: items.length,
      usage: { files: items.length, bytes: items.length * 2048, max_bytes: 200 * 1024 * 1024, over_limit: false },
    })
  }))
}

function Shell({ children }: { children: React.ReactNode }) {
  const { setTarget, api: slot } = useSecondaryRailSlot()
  return (
    <SecondaryRailProvider value={slot}>
      <div ref={setTarget} />
      <div>{children}</div>
    </SecondaryRailProvider>
  )
}

const realMatchMedia = window.matchMedia
beforeEach(() => {
  listReads = 0
  window.matchMedia = ((query: string) => ({
    matches: true, media: query, onchange: null,
    addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
  })) as never
})
afterEach(() => { window.matchMedia = realMatchMedia })

function renderPage(user = makeUser({ has_connectors: true })) {
  return renderWith(<Shell><LibraryRoute /></Shell>, { auth: { user }, referenceData: true })
}

async function openTileMenu(ui: ReturnType<typeof userEvent.setup>, name: string) {
  await ui.click(await screen.findByRole("button", { name: `Create with ${name}` }))
  return screen.findByRole("menu")
}

describe("Create on the Media page", () => {
  it("a tile's + opens a new agent chat on Home with that file, without picking or previewing the tile", async () => {
    libraryHolds([asset("a1", { file_name: "beach.jpg" }), asset("a2", { file_name: "dune.jpg" })])
    const ui = userEvent.setup()
    renderPage()

    const menu = await openTileMenu(ui, "dune.jpg")
    expect(within(menu).getByRole("menuitem", { name: "Create post" })).toBeInTheDocument()
    await ui.click(within(menu).getByRole("menuitem", { name: "Create post in AI Studio" }))

    expect(mockRouter.push).toHaveBeenCalledWith("/app")
    expect(takeStartPhotos().map((pick) => pick.id)).toEqual(["a2"])
    expect(screen.queryByTestId("media-preview-dialog")).not.toBeInTheDocument()
    expect(screen.getByRole("checkbox", { name: "Select dune.jpg" })).not.toBeChecked()
  })

  it("the selection's Create (N) sends the ticked files in the order ticked, naming those past a chat message's 10", async () => {
    const files = Array.from({ length: 12 }, (_, i) => asset(`a${i + 1}`, { file_name: `f${i + 1}.jpg` }))
    libraryHolds(files)
    const ui = userEvent.setup()
    renderPage()

    const boxes = await screen.findAllByRole("checkbox", { name: /^Select f\d+\.jpg$/ })
    for (const n of [3, 1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12]) await ui.click(boxes[n - 1])
    await ui.click(screen.getByRole("button", { name: "Create (12)" }))
    await ui.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "Create post in AI Studio" }))

    expect(takeStartPhotos().map((pick) => pick.id)).toEqual(["a3", "a1", "a2", "a4", "a5", "a6", "a7", "a8", "a9", "a10"])
    expect(toast.info).toHaveBeenCalledWith("2 files weren't added: a chat message takes up to 10.", { description: "f11.jpg, f12.jpg" })
    expect(mockRouter.push).toHaveBeenCalledWith("/app")
  })

  it("Create post opens the composer here with the files attached, and a saved post re-reads the list", async () => {
    const x = makeXConnector({ platform_username: "alice" })
    libraryHolds([asset("a1", { file_name: "beach.jpg" }), asset("a2", { file_name: "dune.jpg" })])
    server.use(
      http.get(api("/api/accounts"), () => HttpResponse.json({ connectors: [x] })),
      http.post(api("/api/posts"), async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>
        return HttpResponse.json(backendPost({ ...body, id: "draft-m" } as Partial<WirePost>), { status: 201 })
      }),
      http.post(api("/api/posts/draft-m/media/from-library"), async ({ request }) => {
        const { asset_id } = (await request.json()) as { asset_id: string }
        return HttpResponse.json({
          id: `m-${asset_id}`, public_url: `https://cdn.test/${asset_id}.jpg`, media_type: "image", mime_type: "image/jpeg",
          file_size: 2048, file_name: `${asset_id}.jpg`, status: "uploaded", position: 0, asset_id,
          uploaded_at: "2026-11-14T10:00:00Z", expires_at: null,
        })
      }),
    )
    const requests = captureRequests()
    const ui = userEvent.setup()
    renderPage()

    await ui.click(await screen.findByRole("checkbox", { name: "Select dune.jpg" }))
    await ui.click(screen.getByRole("checkbox", { name: "Select beach.jpg" }))
    await ui.click(screen.getByRole("button", { name: "Create (2)" }))
    await ui.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "Create post" }))

    const modal = await screen.findByTestId("composer-modal")
    await waitFor(() => expect(within(modal).getAllByTestId("media-item").map((tile) => tile.getAttribute("data-media-id")).filter((id, i, all) => all.indexOf(id) === i))
      .toEqual(["m-a2", "m-a1"]))
    expect((await requests.matching("/api/posts/draft-m/media/from-library")).map((r) => r.jsonBody))
      .toEqual([{ asset_id: "a2" }, { asset_id: "a1" }])
    expect(mockRouter.push).not.toHaveBeenCalled()
  })

  it("Create post waits for an account to post to; AI Studio does not", async () => {
    libraryHolds([asset("a1", { file_name: "beach.jpg" })])
    const ui = userEvent.setup()
    renderPage(makeUser({ has_connectors: false }))

    const menu = await openTileMenu(ui, "beach.jpg")
    expect(within(menu).getByRole("menuitem", { name: "Create post" })).toHaveAttribute("data-disabled")
    expect(within(menu).getByRole("menuitem", { name: "Create post" })).toHaveAccessibleDescription("Connect a channel to create a post")
    expect(within(menu).getByRole("menuitem", { name: "Create post in AI Studio" })).not.toHaveAttribute("data-disabled")
    expect(listReads).toBeGreaterThan(0)
  })
})
