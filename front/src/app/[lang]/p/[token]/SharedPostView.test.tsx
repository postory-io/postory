import { describe, expect, it } from "vitest"
import { renderWithProviders, screen, userEvent } from "@/test/render"
import type { SharedPostPreview } from "@/services/postShareLinks"
import { SharedPostView } from "./SharedPostView"

const preview: SharedPostPreview = {
  accounts: [
    {
      platform: "x",
      handle: "acme_x",
      display_name: "Acme",
      handle_prefix: "@",
      avatar_url: null,
      verified_type: null,
      parts: [
        { kind: "thread", text: "Shared part one", media: [{ url: "https://cdn.test/a.jpg", media_type: "image", mime_type: "image/jpeg", width: null, height: null }] },
        { kind: "thread", text: "Shared part two", media: [] },
        { kind: "comment", text: "Link in the comment", media: [] },
      ],
    },
    {
      platform: "threads",
      handle: "acme_threads",
      display_name: null,
      handle_prefix: "@",
      avatar_url: null,
      verified_type: null,
      parts: [{ kind: "thread", text: "Threads own version", media: [] }],
    },
  ],
}

describe("SharedPostView", () => {
  it("shows the first account's parts, media and first comment", () => {
    renderWithProviders(<SharedPostView preview={preview} />)
    expect(screen.getByText("Shared part one")).toBeInTheDocument()
    expect(screen.getByText("Shared part two")).toBeInTheDocument()
    expect(screen.getByText("First comment")).toBeInTheDocument()
    expect(screen.getByText("Link in the comment")).toBeInTheDocument()
    expect(document.querySelector('img[src="https://cdn.test/a.jpg"]')).not.toBeNull()
    // The composer's own network card: the client reads the post the owner previewed.
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-network", "x")
  })

  it("draws a draft with no account yet as our own thread", () => {
    renderWithProviders(<SharedPostView preview={{ accounts: [{ ...preview.accounts[1], platform: null, handle: null }] }} />)
    expect(screen.getByText("Threads own version")).toBeInTheDocument()
    expect(screen.queryByTestId("network-post-card")).not.toBeInTheDocument()
  })

  it("switches to another account's own version by its tab", async () => {
    renderWithProviders(<SharedPostView preview={preview} />)
    await userEvent.click(screen.getByRole("tab", { name: /@acme_threads/ }))
    expect(screen.getByText("Threads own version")).toBeInTheDocument()
    expect(screen.queryByText("Shared part one")).not.toBeInTheDocument()
    expect(screen.queryByText("First comment")).not.toBeInTheDocument()
  })

  it("shows no tabs for a one-account post", () => {
    renderWithProviders(<SharedPostView preview={{ accounts: [preview.accounts[1]] }} />)
    expect(screen.queryByRole("tab")).not.toBeInTheDocument()
    expect(screen.getByText("Threads own version")).toBeInTheDocument()
  })

  const card = (account: Partial<SharedPostPreview["accounts"][number]>) =>
    renderWithProviders(<SharedPostView preview={{ accounts: [{ ...preview.accounts[1], ...account }] }} />)

  it("draws a YouTube video with its title and cover, and asks a visitor for no title", () => {
    const parts = [{ kind: "thread" as const, text: "Description", media: [{ url: "https://cdn.test/v.mp4", media_type: "video", mime_type: "video/mp4", width: 1920, height: 1080 }] }]
    const { unmount } = card({ platform: "youtube", parts, settings: { title: "How we brew", privacy_status: "unlisted" }, cover_url: "https://cdn.test/cover.png" })
    expect(screen.getByTestId("network-card-yt-title")).toHaveTextContent("How we brew")
    expect(screen.getByTestId("network-card-yt-privacy")).toHaveTextContent("Unlisted")
    expect(document.querySelector('[poster="https://cdn.test/cover.png"], img[src="https://cdn.test/cover.png"]')).not.toBeNull()
    unmount()
    card({ platform: "youtube", parts, settings: { privacy_status: "unlisted" } })
    expect(screen.queryByTestId("network-card-yt-title")).not.toBeInTheDocument()
  })

  it("draws a story as a story, with none of its text", () => {
    card({
      platform: "instagram", post_type: { kind: "story", label: "Story", caption: false, comments: false, frame: "vertical" },
      parts: [{ kind: "thread", text: "Not on a story", media: [{ url: "https://cdn.test/a.jpg", media_type: "image", mime_type: "image/jpeg" }] }],
    })
    expect(screen.getByTestId("network-post-card")).toHaveAttribute("data-post-type", "story")
    expect(screen.queryByText("Not on a story", { exact: true })).not.toBeInTheDocument()
  })

  it("shows a Pin's title and its site, and a toot behind its warning", () => {
    const { unmount } = card({ platform: "pinterest", settings: { title: "Tea shelf", link_domain: "shop.example" } })
    expect(screen.getByText("Tea shelf")).toBeInTheDocument()
    expect(screen.getByText("shop.example")).toBeInTheDocument()
    unmount()
    card({ platform: "mastodon", settings: { spoiler_text: "Plot twist" } })
    expect(screen.getByText("Plot twist")).toBeInTheDocument()
  })

  it("names a channel by its handle as its network writes it, else by its name", () => {
    renderWithProviders(<SharedPostView preview={{ accounts: [
      { ...preview.accounts[1], platform: "linkedin", handle: "Jane Doe", handle_prefix: "" },
      { ...preview.accounts[1], platform: "discord", handle: "", display_name: "Tea Club" },
    ] }} />)
    expect(screen.getByRole("tab", { name: /Jane Doe/ })).not.toHaveTextContent("@")
    expect(screen.getByRole("tab", { name: /Tea Club/ })).toBeInTheDocument()
  })
})
