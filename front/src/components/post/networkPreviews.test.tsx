/**
 * A post the way its network shows it: media first with a
 * folded caption (Instagram), text first with comments (Facebook). The composer,
 * the calendar's peek and the share pages draw each network's card
 * (`network-card/`).
 */
import { describe, expect, test, vi } from "vitest"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { renderWithProviders, screen, userEvent } from "@/test/render"
import type { ComposerView } from "@/components/post/composerContext"
import { ComposerPreviewPane } from "./ComposerPreviewPane"
import { captionFold } from "@/lib/networkFold"
import { PostTypePicker } from "./PostTypePicker"

const catalog = networksCatalog()

const LONG = "Morning light over the old town. We walked for hours and found the best coffee in a tiny courtyard cafe that only locals know about. Worth every step."

describe("captionFold", () => {
  test("folds past about 125 characters or two lines, at a word", () => {
    expect(captionFold("short")).toBeNull()
    const cut = captionFold(LONG)!
    expect(cut.length).toBeLessThanOrEqual(125)
    expect(LONG.startsWith(cut)).toBe(true)
    expect(cut.endsWith(" ")).toBe(false)
    expect(captionFold("one\ntwo\nthree")).toBe("one\ntwo")
  })
})

describe("PostTypePicker", () => {
  test("offers the network's post types and picks one", async () => {
    setNetworksCatalog(catalog)
    const user = userEvent.setup()
    const onChange = vi.fn()
    renderWithProviders(<PostTypePicker platform="instagram" value={undefined} onChange={onChange} label="Post type" />)
    const radios = screen.getAllByRole("radio")
    expect(radios.map((radio) => radio.textContent)).toEqual(["Post", "Carousel", "Reel", "Story"])
    expect(radios[0]).toHaveAttribute("aria-checked", "true")
    await user.click(screen.getByRole("radio", { name: "Reel" }))
    expect(onChange).toHaveBeenCalledWith("reel")
  })

  test("nothing for a network with one kind of post", () => {
    setNetworksCatalog(catalog)
    const { container } = renderWithProviders(<PostTypePicker platform="x" value={undefined} onChange={vi.fn()} label="Post type" />)
    expect(container).toBeEmptyDOMElement()
  })
})

function view(platform: string, networkSettings: Record<string, unknown> = {}, patch = vi.fn(), state = "ready"): ComposerView {
  const connector = { id: "c1", platform, platform_username: "janet", platform_display_name: "Janet Page", platform_avatar_url: null, verified_type: null }
  return {
    variantConnectors: [],
    activeCopyTarget: "shared",
    composerConnector: connector,
    effectivePartsFor: () => [{ content: "Hello", mediaIds: [], delaySeconds: null }],
    canonicalParts: () => [{ content: "Hello", mediaIds: [], delaySeconds: null }],
    newPostMedia: [],
    threadMedia: [],
    threadInitialParts: [],
    settingsForConnection: () => ({ isGhost: false, networkSettings }),
    patchConnectionPlatformSettings: patch,
    firstComment: "",
    firstCommentDelaySeconds: null,
    commentOverrides: {},
    publishPrefs: {},
    ensurePublishPrefs: vi.fn(),
    user: null,
    newPostIsGhost: false,
    initialPost: undefined,
    channelStateOf: () => state,
  } as unknown as ComposerView
}

describe("ComposerPreviewPane picks the look from the catalog", () => {
  test("Instagram: media first, its post types, and a pick saves the account's setting", async () => {
    setNetworksCatalog(catalog)
    const user = userEvent.setup()
    const patch = vi.fn()
    renderWithProviders(<ComposerPreviewPane c={view("instagram", { post_type: "reel" }, patch)} />)
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-network", "instagram")
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-post-type", "reel")
    expect(screen.getByTestId("network-card-frame")).toHaveAttribute("data-frame", "vertical")
    await user.click(screen.getByRole("radio", { name: "Story" }))
    expect(patch).toHaveBeenCalledWith("c1", { networkSettings: { post_type: "story" } })
  })

  test("Facebook: the Page's name and the text first", () => {
    setNetworksCatalog(catalog)
    renderWithProviders(<ComposerPreviewPane c={view("facebook")} />)
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-network", "facebook")
    expect(screen.getByTestId("network-post-card")).toHaveTextContent(/Janet Page.*Hello/)
    expect(screen.getAllByRole("radio")).toHaveLength(2)
  })

  test("a Facebook post already published keeps its type: no picker to toggle", () => {
    setNetworksCatalog(catalog)
    renderWithProviders(<ComposerPreviewPane c={view("facebook", { post_type: "post" }, vi.fn(), "published")} />)
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-network", "facebook")
    expect(screen.queryByTestId("post-type-picker")).not.toBeInTheDocument()
  })

  test("X: its own card, no post type picker", () => {
    setNetworksCatalog(catalog)
    renderWithProviders(<ComposerPreviewPane c={view("x")} />)
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-network", "x")
    expect(screen.queryByRole("radio")).not.toBeInTheDocument()
    expect(screen.getByText("@janet")).toBeInTheDocument()
  })
})
