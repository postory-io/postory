/**
 * A chat card on one account draws that account's network
 * settings as the calendar's card does — a YouTube video's title (the agent
 * writes it into the account's entry), a toot's content warning.
 */
import { fireEvent, screen, waitFor } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import { makeConnector } from "@/test/factories/connectors"
import { renderWith } from "@/test/render/providers"
import type { SessionPost } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  getPost: vi.fn(async () => { throw new Error("not needed") }),
}))
const updateSessionPost = vi.fn(async () => ({ id: "chat", posts: [] }))
vi.mock("@/services/sessions", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/sessions")>(),
  updateSessionPost: (...args: unknown[]) => updateSessionPost(...(args as [])),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))

function renderCard(platform: string, networkSettings: Record<string, unknown>) {
  const account = makeConnector({ id: `conn-${platform}`, platform, platform_username: "chan" })
  const post = {
    id: "card-1", post: "The description", parts: null, isThread: false, model: null,
    dbPostId: "shadow-1", socialConnectionId: account.id,
    perConnectionSettings: { [account.id]: { networkSettings } },
  } as unknown as SessionPost
  renderWith(<SessionPostCard post={post} sessionId="chat" connectors={[account]} onRegenerate={vi.fn()} />,
    { auth: true, referenceData: true })
}

beforeEach(() => {
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(globalThis as { CSS?: unknown }).CSS = css
})

it("draws a YouTube card's title from the account's settings", () => {
  renderCard("youtube", { title: "The AI title", tags: ["ai"] })
  expect(screen.getByTestId("network-card-yt-title")).toHaveTextContent("The AI title")
})

it("folds a Mastodon card's text under its content warning", () => {
  renderCard("mastodon", { spoiler_text: "Spoilers ahead" })
  // On the card itself, beside the settings strip's own summary of it.
  const onCard = screen.getAllByText("Spoilers ahead").filter((el) => !el.closest("[data-testid=network-settings-panel]"))
  expect(onCard).toHaveLength(1)
})

it("opens the title with the description and saves it to the account on blur", async () => {
  renderCard("youtube", { title: "The AI title", tags: ["ai"] })
  fireEvent.click(screen.getByTestId("network-card-yt-title"))
  const title = screen.getByTestId("card-title-input")
  expect(title).toHaveFocus()
  fireEvent.change(title, { target: { value: "My own title" } })
  fireEvent.blur(title)
  await waitFor(() => expect(updateSessionPost).toHaveBeenCalledWith("chat", "card-1", {
    connectionPlatformSettings: { "conn-youtube": { networkSettings: { title: "My own title", tags: ["ai"] } } },
  }))
})
