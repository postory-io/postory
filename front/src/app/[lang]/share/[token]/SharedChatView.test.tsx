import { http } from "msw"
import { describe, expect, it, vi } from "vitest"
import { renderWithProviders, screen, userEvent, within } from "@/test/render"
import { server } from "@/test/msw/server"
import type { SharedChat, SharedChatAction, SharedChatMedia, SharedChatMessage } from "@/services/chatShareLinks"
import { SharedChatView } from "./SharedChatView"
import { SharedChatActions } from "./SharedChatActions"
import { actionRows } from "./sharedChatMessages"

vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ isAuthenticated: false, isLoading: false }) }))

const message = (over: Partial<SharedChatMessage>): SharedChatMessage => ({
  role: "agent", content: "", sent_at: "2026-12-12T08:00:00Z", media: [], files: [], documents: [], sources: [], actions: [], page: null, ...over,
})
const media = (over: Partial<SharedChatMedia>): SharedChatMedia => ({ kind: "image", made: false, number: 1, url: "https://cdn.test/1.jpg", ...over })
const chat = (messages: SharedChatMessage[], posts: SharedChat["posts"] = []): SharedChat => ({ title: "Launch week", messages, posts })

const account = { platform: "x", handle: "acme_x", display_name: "Acme", avatar_url: null, handle_prefix: "@" }
const POSTS: SharedChat["posts"] = [{
  number: 2,
  accounts: [{ ...account, verified_type: null, parts: [{ kind: "thread", text: "The post itself", media: [] }] }],
}]

describe("SharedChatView", () => {
  it("draws sent files, documents, pages, inline files and sources, and asks the API nothing", async () => {
    const asked = vi.fn()
    server.use(http.all("*/api/*", ({ request }) => { asked(request.url) }))
    renderWithProviders(<SharedChatView chat={chat([
      message({
        role: "user",
        content: "Use these",
        media: [media({}), media({ kind: "video", number: 1, url: null })],
        documents: [{ name: "plan.pdf", pages: 4 }],
        page: { title: "The launch page", host: "acme.test", text: "A quoted line" },
      }),
      message({
        content: "Two takes:\n\n![Take one](00000001:0)",
        files: [{ ref: "00000001:0", url: "https://cdn.test/take.mp3", kind: "audio", host: "cdn.test", name: "take.mp3" }],
        sources: [{ title: "A source", url: "https://source.test/a" }],
      }),
    ])} />)

    expect(screen.getByRole("heading", { level: 1, name: "Launch week" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Open Photo 1" })).toBeInTheDocument()
    expect(screen.getByTestId("shared-chat-media-gone")).toHaveTextContent("Video 1 is no longer available")
    expect(screen.getByText("plan.pdf")).toBeInTheDocument()
    const page = screen.getByTestId("shared-chat-page")
    expect(page).toHaveTextContent("The launch page")
    expect(within(page).queryByRole("link")).toBeNull()
    expect(await screen.findByText("take.mp3")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /source/i })).toBeInTheDocument()
    // No posts: no second column and no tabs. Nothing to write in either.
    expect(screen.queryByRole("tab")).toBeNull()
    expect(screen.queryByRole("textbox")).toBeNull()
    expect(asked).not.toHaveBeenCalled()
  })

  it("reads no link card for a post: that needs a login", async () => {
    const asked = vi.fn()
    server.use(http.all("*/api/*", ({ request }) => { asked(request.url) }))
    const parts = ["One https://a.test/1", "Two https://a.test/2"].map((text) => ({ kind: "thread" as const, text, media: [] }))
    renderWithProviders(<SharedChatView chat={chat([message({ content: "Done" })], [{
      number: 1, accounts: [{ ...account, verified_type: null, parts }],
    }])} />)
    // The card waits half a second before it reads (`useLinkCard`).
    await new Promise((done) => setTimeout(done, 700))
    expect(asked).not.toHaveBeenCalled()
  })

  it("opens a made picture with the words it was made from", async () => {
    renderWithProviders(<SharedChatView chat={chat([
      message({ role: "user", content: "Make one", media: [media({ url: "https://cdn.test/sent.jpg" })] }),
      message({ content: "Done", media: [media({ number: 2, made: true, url: "https://cdn.test/made.jpg", prompt: "A red door at dusk" })] }),
    ])} />)
    await userEvent.click(screen.getByRole("button", { name: "Open Photo 2" }))
    expect(await screen.findByTestId("shared-chat-prompt")).toHaveTextContent("A red door at dusk")
  })

  it("shows the chat's posts in a tab of their own and opens one from its action", async () => {
    Element.prototype.scrollIntoView = vi.fn()
    window.scrollTo = vi.fn() as unknown as typeof window.scrollTo
    renderWithProviders(<SharedChatView chat={chat([
      message({ content: "Scheduled.", actions: [{ action: "scheduled", current: "scheduled", at: "2026-12-14T09:00:00Z", on_post: 2, accounts: [account], deliveries: [] }] }),
    ], POSTS)} />)
    expect(screen.getByRole("tab", { name: "Chat" })).toHaveAttribute("aria-selected", "true")
    expect(within(screen.getByTestId("shared-chat-posts")).getByText("The post itself")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Post 2" }))
    expect(screen.getByRole("tab", { name: /Posts/ })).toHaveAttribute("aria-selected", "true")
    expect(document.activeElement).toHaveTextContent("Post 2")
  })
})

describe("actionRows", () => {
  const action = (over: Partial<SharedChatAction>): SharedChatAction => ({ action: "scheduled", current: null, at: null, on_post: 1, accounts: [account], deliveries: [], ...over })

  it("gives each published account its own row with its live link", () => {
    const rows = actionRows([action({
      action: "published", current: "published",
      deliveries: [{ account, status: "published", url: "https://x.com/acme_x/status/1" }],
    })])
    expect(rows).toMatchObject([{ label: "published", url: "https://x.com/acme_x/status/1", post: 1 }])
  })

  it("says a schedule taken back as cancelled, joins the same ones and leaves the owner's own screens out", () => {
    expect(actionRows([action({ current: "cancelled" }), action({ current: "cancelled" }), action({ action: "opened" })]))
      .toMatchObject([{ label: "scheduled_cancelled", count: 2 }])
  })

  it("keeps two channels with no handle apart, each by its name", () => {
    const discord = (display_name: string) => ({ platform: "discord", handle: "", display_name, avatar_url: null, handle_prefix: "@" })
    const [tea, coffee] = [discord("Tea Club"), discord("Coffee Club")]
    // One is live already, the other still says where it stands.
    const actions = [action({ current: "scheduled", accounts: [tea, coffee], deliveries: [{ account: tea, status: "published", url: null }] })]
    renderWithProviders(<SharedChatActions actions={actions} onOpenPost={vi.fn()} />)
    expect(screen.getByText("Tea Club")).toBeInTheDocument()
    expect(screen.getByText("Coffee Club")).toBeInTheDocument()
  })
})
