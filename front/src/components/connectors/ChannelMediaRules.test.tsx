import { afterEach, describe, expect, it } from "vitest"
import userEvent from "@testing-library/user-event"
import { postTypeFor, setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { renderWithProviders, screen } from "@/test/render"
import { ChannelMediaRules } from "./ChannelMediaRules"

afterEach(() => setNetworksCatalog(networksCatalog()))

const toggle = () => screen.getByRole("button", { name: /Media limits/ })
const panel = () => document.getElementById(toggle().getAttribute("aria-controls")!)!
const row = (label: RegExp) => screen.getByText(label).closest("li")!

describe("media limits on a channel card", () => {
  it("is collapsed until the toggle opens it, by keyboard too", async () => {
    setNetworksCatalog(networksCatalog())
    const user = userEvent.setup()
    renderWithProviders(<ChannelMediaRules platform="x" />)
    expect(toggle()).toHaveAttribute("aria-expanded", "false")
    expect(panel()).not.toBeVisible()

    toggle().focus()
    await user.keyboard("{Enter}")
    expect(toggle()).toHaveAttribute("aria-expanded", "true")
    expect(panel()).toBeVisible()

    await user.keyboard(" ")
    expect(toggle()).toHaveAttribute("aria-expanded", "false")
    expect(panel()).not.toBeVisible()
  })

  it("X: its own photo, video and GIF numbers, no generic post-type row", async () => {
    setNetworksCatalog(networksCatalog())
    renderWithProviders(<ChannelMediaRules platform="x" />)
    await userEvent.setup().click(toggle())
    expect(row(/^Photos$/)).toHaveTextContent(/^Photos·20 per post·up to 5 MB each$/)
    expect(row(/^Video$/)).toHaveTextContent(/^Video·1 per post·up to 512 MB each$/)
    expect(row(/^GIF$/)).toHaveTextContent(/^GIF·1 per post·up to 8 MB each$/)
    expect(screen.getByText("Photos or a video, not both").closest("li")).toHaveTextContent(
      /^Photos or a video, not both·a GIF goes alone$/,
    )
    expect(screen.queryByText("Post types")).toBeNull()
  })

  it("Discord: several GIFs go together, never with photos or a video", async () => {
    setNetworksCatalog(networksCatalog())
    renderWithProviders(<ChannelMediaRules platform="discord" />)
    await userEvent.setup().click(toggle())
    expect(screen.getByText(/GIFs can't go with photos or videos/)).toBeInTheDocument()
    expect(screen.queryByText(/a GIF goes alone/)).toBeNull()
  })

  it("says what audio a network takes: Telegram MP3 and M4A, Mastodon every type, X none", async () => {
    setNetworksCatalog(networksCatalog())
    const user = userEvent.setup()
    const { unmount } = renderWithProviders(<ChannelMediaRules platform="telegram" />)
    await user.click(toggle())
    expect(row(/^Audio$/)).toHaveTextContent(/^Audio·1 file, alone·up to 50 MB each·MP3, M4A$/)
    unmount()
    const mastodon = renderWithProviders(<ChannelMediaRules platform="mastodon" />)
    await user.click(toggle())
    expect(row(/^Audio$/)).toHaveTextContent(/^Audio·1 file, alone·up to 50 MB each·MP3, M4A, WAV, OGG$/)
    mastodon.unmount()
    renderWithProviders(<ChannelMediaRules platform="x" />)
    await user.click(toggle())
    expect(screen.getByText("No audio").closest("li")).toHaveTextContent(/^No audio$/)
    expect(screen.queryByText(/^Audio$/)).toBeNull()
  })

  it("Bluesky: the lexicon's 300,000,000 bytes read as whole MB, the duration in minutes", async () => {
    setNetworksCatalog(networksCatalog())
    renderWithProviders(<ChannelMediaRules platform="bluesky" />)
    await userEvent.setup().click(toggle())
    expect(row(/^Video$/)).toHaveTextContent(/^Video·1 per post·up to 286 MB each·up to 10 min long$/)
    expect(screen.queryByText(/^GIF$/)).toBeNull()
  })

  it("Instagram: each post type with its own counts, limits and ratio", async () => {
    setNetworksCatalog(networksCatalog())
    renderWithProviders(<ChannelMediaRules platform="instagram" />)
    await userEvent.setup().click(toggle())
    expect(screen.getByText("Photos and videos can go in one post")).toBeInTheDocument()
    expect(screen.getByText("Post types")).toBeInTheDocument()
    expect(row(/^Post$/)).toHaveTextContent(/^Post·1 photo or video·ratio 4:5–1\.91:1$/)
    expect(row(/^Carousel$/)).toHaveTextContent(/^Carousel·2–20 photos or videos·ratio 4:5–1\.91:1$/)
    expect(row(/^Reel$/)).toHaveTextContent(/^Reel·1 video$/)
    expect(row(/^Story$/)).toHaveTextContent(/^Story·1 photo or video·up to 100 MB·up to 1 min long·no caption$/)
  })

  it("a video's cover setting never takes the photo row of a network that posts photos", async () => {
    setNetworksCatalog(networksCatalog())
    const user = userEvent.setup()
    for (const platform of ["instagram", "facebook", "pinterest", "linkedin", "telegram", "mastodon"]) {
      const { unmount } = renderWithProviders(<ChannelMediaRules platform={platform} />)
      await user.click(toggle())
      expect(row(/^Photos$/), platform).toHaveTextContent(/^Photos·\d+ per post/)
      expect(screen.queryByText("Cover"), platform).toBeNull()
      unmount()
    }
  })

  it("Facebook: a post takes up to 10, a reel its own 90 seconds", async () => {
    setNetworksCatalog(networksCatalog())
    renderWithProviders(<ChannelMediaRules platform="facebook" />)
    await userEvent.setup().click(toggle())
    expect(row(/^Post$/)).toHaveTextContent(/^Post·up to 10 photos or 1 video$/)
    expect(row(/^Reel$/)).toHaveTextContent(/^Reel·1 video·up to 90 sec long$/)
  })

  it("infers a lone photo and preserves an explicit video choice", () => {
    const catalog = networksCatalog()
    const base = catalog.networks.find((n) => n.platform === "instagram")!
    const post = base.post_types[0]
    catalog.networks.push({ ...base, platform: "tiktok", auto_post_types: [
      { min_items: 0, post_type: "video" }, { min_items: 2, post_type: "photo" },
    ], post_types: [
      { ...post, id: "video", media_kinds: ["video"], max_items: 1 },
      { ...post, id: "photo", media_kinds: ["image"], max_items: 35 },
    ] })
    setNetworksCatalog(catalog)
    expect(postTypeFor("tiktok", undefined, 1, "image")?.id).toBe("photo")
    expect(postTypeFor("tiktok", undefined, 1, "video")?.id).toBe("video")
    expect(postTypeFor("tiktok", "video", 1, "image")?.id).toBe("video")
  })
})
