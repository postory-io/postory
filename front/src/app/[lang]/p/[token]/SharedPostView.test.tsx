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
})
