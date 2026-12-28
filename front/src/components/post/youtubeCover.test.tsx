/**
 * A YouTube video's cover is the account's setting: the Cover
 * widget uploads to or picks from the library and stores only the file's id,
 * the previews draw it in both frames, the media limits say where it is set,
 * and the description's `<`/`>` is caught before Schedule.
 */
import { useState } from "react"
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { makeConnector } from "@/test/factories"
import { networksCatalog } from "@/test/factories/networks"
import { makePostMedia, makeVideoMedia } from "@/test/factories/posts"
import { renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render"
import { ChannelMediaRules } from "@/components/connectors/ChannelMediaRules"
import { NetworkPostCard } from "./network-card/NetworkPostCard"
import { NetworkSettingsPanel } from "./NetworkSettingsPanel"
import { CoverSettingInput } from "./CoverSettingInput"
import { multipartTextError } from "./composerTextIssue"

const library = vi.hoisted(() => ({
  getLibraryAsset: vi.fn(),
  uploadLibraryFile: vi.fn(),
}))
vi.mock("@/services/mediaLibrary", async (actual) => ({
  ...(await actual<typeof import("@/services/mediaLibrary")>()),
  getLibraryAsset: library.getLibraryAsset,
  uploadLibraryFile: library.uploadLibraryFile,
}))

const asset = (id: string) => ({ id, url: `https://media.test.postory/library/${id}.png`, file_name: `${id}.png`,
  media_type: "image", mime_type: "image/png", file_size: 10, created_at: "2026-11-28T00:00:00Z", used_in_posts: 0 })

/** The test catalog with YouTube as the backend describes it to an admin (a preview network). */
function withYouTube() {
  setNetworksCatalog(networksCatalog())
}

beforeEach(() => {
  library.getLibraryAsset.mockReset()
  library.uploadLibraryFile.mockReset()
})
afterEach(() => setNetworksCatalog(networksCatalog()))

function Cover({ initial = null, onChange }: { initial?: string | null; onChange?: (value: string | null) => void }) {
  const [value, setValue] = useState<string | null>(initial)
  return <CoverSettingInput label="Cover" value={value} onChange={(next) => { onChange?.(next); setValue(next) }} />
}

describe("the Cover widget", () => {
  test("Upload puts a JPEG or PNG in the library and stores only its id; Remove clears it", async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    library.uploadLibraryFile.mockResolvedValue(asset("a1"))
    renderWithProviders(<Cover onChange={onChange} />)
    expect(screen.queryByTestId("cover-remove")).not.toBeInTheDocument()

    await user.upload(screen.getByTestId("cover-file-input"), new File(["x"], "thumb.png", { type: "image/png" }))
    expect(library.uploadLibraryFile).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenLastCalledWith("a1")
    await waitFor(() => expect(within(screen.getByTestId("cover-thumbnail")).getByRole("img"))
      .toHaveAttribute("src", "https://media.test.postory/library/a1.png"))
    // Just uploaded: shown at once, never read back.
    expect(library.getLibraryAsset).not.toHaveBeenCalled()

    await user.click(screen.getByTestId("cover-remove"))
    expect(onChange).toHaveBeenLastCalledWith(null)
    expect(screen.queryByRole("img")).not.toBeInTheDocument()
  })

  test("a WebP file is refused before any upload", async () => {
    const user = userEvent.setup({ applyAccept: false })
    const onChange = vi.fn()
    renderWithProviders(<Cover onChange={onChange} />)
    await user.upload(screen.getByTestId("cover-file-input"), new File(["x"], "thumb.webp", { type: "image/webp" }))
    expect(library.uploadLibraryFile).not.toHaveBeenCalled()
    expect(onChange).not.toHaveBeenCalled()
  })

  test("a saved cover is read from the library by its id", async () => {
    library.getLibraryAsset.mockResolvedValue(asset("saved1"))
    renderWithProviders(<Cover initial="saved1" />)
    await waitFor(() => expect(screen.getByRole("img")).toHaveAttribute("src", "https://media.test.postory/library/saved1.png"))
    expect(library.getLibraryAsset).toHaveBeenCalledWith("saved1")
  })
})

describe("the YouTube settings panel", () => {
  const youtube = makeConnector({ platform: "youtube", platform_username: "chan" })

  test("draws the Cover row with its hint, and its header says Cover set", async () => {
    withYouTube()
    library.getLibraryAsset.mockResolvedValue(asset("c9"))
    renderWithProviders(
      <NetworkSettingsPanel connector={youtube} values={{ title: "Clip", thumbnail_media_id: "c9" }} onChange={vi.fn()}
        context={{ isThread: false, hasMedia: true }} defaultOpen itemCount={1} mediaKind="video" />,
    )
    expect(screen.getByRole("button", { expanded: true })).toHaveTextContent("Cover set")
    const row = screen.getByTestId("cover-setting").closest("[data-field]")!
    expect(row).toHaveAttribute("data-field", "thumbnail_media_id")
    expect(row).toHaveTextContent("Custom thumbnail · JPEG or PNG, 1280×720 recommended")
  })

  test("a post whose photo beside the video is its cover is told to set one here", () => {
    withYouTube()
    renderWithProviders(
      <NetworkSettingsPanel connector={youtube} values={{ title: "Clip" }} onChange={vi.fn()}
        context={{ isThread: false, hasMedia: true }} defaultOpen itemCount={2} mediaKind="video" />,
    )
    expect(screen.getByTestId("cover-setting").closest("[data-field]"))
      .toHaveTextContent("Your post's photo is the cover for now and goes to every channel — set one here instead.")
  })
})

test("a photo beside the video is no cover where photos are posts of their own (Telegram)", () => {
  withYouTube()
  renderWithProviders(
    <NetworkSettingsPanel connector={makeConnector({ platform: "telegram", platform_username: "chan" })} values={{}} onChange={vi.fn()}
      context={{ isThread: false, hasMedia: true, hasVideo: true }} defaultOpen itemCount={2} mediaKind="video" />,
  )
  expect(screen.getByTestId("cover-setting").closest("[data-field]")).not.toHaveTextContent("is the cover for now")
})

describe("YouTube's preview with the Cover setting", () => {
  test.each([
    ["landscape", { width: 1920, height: 1080, durationSeconds: 95 }],
    ["short", { width: 1080, height: 1920, durationSeconds: 30 }],
  ])("the %s frame draws the setting's cover over the video, not the legacy photo", async (frame, facts) => {
    library.getLibraryAsset.mockResolvedValue(asset(`p-${frame}`))
    const legacy = makePostMedia({ position: 1 })
    renderWithProviders(<NetworkPostCard post={{
      platform: "youtube", author: { name: "Chan", handle: "chan" }, time: "now", link: null,
      parts: [{ content: "Hi", media: [makeVideoMedia(10_000_000, facts), legacy] }],
      settings: { title: "Clip", thumbnail_media_id: `p-${frame}` },
    }} />)
    expect(screen.getByTestId("network-card-frame")).toHaveAttribute("data-frame", frame)
    await waitFor(() => expect(screen.getByTestId("media-video"))
      .toHaveAttribute("poster", `https://media.test.postory/library/p-${frame}.png`))
  })

  test("no setting: an older post's photo is still the 16:9 cover", () => {
    const legacy = makePostMedia({ position: 1 })
    renderWithProviders(<NetworkPostCard post={{
      platform: "youtube", author: { name: "Chan", handle: "chan" }, time: "now", link: null,
      parts: [{ content: "Hi", media: [makeVideoMedia(10_000_000, { width: 1920, height: 1080 }), legacy] }],
      settings: { title: "Clip" },
    }} />)
    expect(screen.getByTestId("media-video")).toHaveAttribute("poster", legacy.publicUrl)
    expect(library.getLibraryAsset).not.toHaveBeenCalled()
  })
})

describe("YouTube's rules where the user reads them", () => {
  test("media limits: one video, and the cover is set in the settings", async () => {
    withYouTube()
    renderWithProviders(<ChannelMediaRules platform="youtube" />)
    await userEvent.setup().click(screen.getByRole("button", { name: "Media limits" }))
    expect(screen.getByText(/^Cover$/).closest("li")).toHaveTextContent(/^Cover·set in YouTube settings·up to 8 MB each·JPEG, PNG$/)
    expect(screen.getByText(/^Video$/).closest("li")).toHaveTextContent(/^Video·1 per post/)
    expect(screen.queryByText("Photos and videos can go in one post")).not.toBeInTheDocument()
  })

  test("a description with < or > is refused before Schedule, in the server's words", () => {
    const intl = { formatMessage: ({ defaultMessage }: { defaultMessage?: unknown }) => String(defaultMessage) }
    const target = { platform: "youtube" }
    expect(multipartTextError(intl as never, target, [{ content: "Watch <this>", mediaIds: [] }]))
      .toBe("A YouTube description can't contain < or >.")
    expect(multipartTextError(intl as never, target, [{ content: "Watch https://postory.io/a?b=1", mediaIds: [] }])).toBeNull()
  })
})
