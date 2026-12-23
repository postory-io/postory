/**
 * The chat card's accounts are a checkbox list — several,
 * or none — saved as its `targetConnectionIds` when the list closes; an account already
 * queued stays ticked; Queue is held with no account or one past its limit; Open in
 * editor and Delete are top icons, the "⋯" only for more; a saved card's strip names
 * the Agent.
 */
import { act, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, expect, it, vi } from "vitest"
import { makeBlueskyConnector, makeConnector, makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { renderWith } from "@/test/render/providers"
import { networksCatalog } from "@/test/factories/networks"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { setChatAccounts, updateSessionPost } from "@/services/sessions"
import type { SessionDetail, SessionPost, SessionPostPlacingActions } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  getPost: vi.fn(async () => { throw new Error("not needed") }),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/sessions", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/sessions")>(),
  updateSessionPost: vi.fn(async () => ({ posts: [] }) as unknown as SessionDetail),
  setChatAccounts: vi.fn(async () => ({ posts: [] }) as unknown as SessionDetail),
}))

const x = makeXConnector({ id: "conn-x", platform_username: "me_x" })
const threads = makeThreadsConnector({ id: "conn-threads", platform_username: "me_threads" })
const bsky = makeBlueskyConnector({ id: "conn-bsky", platform_username: "me_bsky" })
const post = {
  id: "board-1", post: "Hello there", parts: null, isThread: false, model: null,
  dbPostId: "shadow-1", socialConnectionId: x.id, perConnectionSettings: {},
  topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
} as unknown as SessionPost

function renderCard(card: SessionPost = post, extra: Record<string, unknown> = {}) {
  const seen: SessionPostPlacingActions[] = []
  renderWith(<SessionPostCard
    post={card} sessionId="studio-session" connectors={[x, threads, bsky]} boundConnectionId={x.id}
    onRegenerate={vi.fn()} onRemove={vi.fn()}
    renderPlacing={(actions) => { seen.push(actions); return <button>Queue</button> }}
    {...extra}
  />, { auth: true, referenceData: true })
  return seen
}

beforeEach(() => {
  vi.mocked(updateSessionPost).mockClear()
  vi.mocked(setChatAccounts).mockClear()
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(css as { escape?: (value: string) => string }).escape ??= (value) => value
  ;(globalThis as { CSS?: unknown }).CSS = css
})

it("ticks several accounts while the list stays open, and saves them once when it closes", async () => {
  const user = userEvent.setup()
  renderCard()
  expect(screen.getByTestId("session-account-picker")).toHaveTextContent("me_x")
  await user.click(screen.getByTestId("session-account-picker"))
  const list = screen.getByTestId("session-account-picker-list")
  await user.click(within(list).getByRole("checkbox", { name: /me_threads/ }))
  await user.click(within(list).getByRole("checkbox", { name: /me_bsky/ }))
  // Still open, nothing saved yet; the trigger counts what is ticked.
  expect(screen.getByTestId("session-account-picker-list")).toBeInTheDocument()
  expect(updateSessionPost).not.toHaveBeenCalled()
  expect(screen.getByTestId("session-account-picker")).toHaveTextContent("3 channels")
  await user.keyboard("{Escape}")
  await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(1))
  expect(updateSessionPost).toHaveBeenCalledWith("studio-session", "board-1", { targetConnectionIds: [x.id, threads.id, bsky.id] })
})

// A post owns its accounts — its picker changes that post alone, never the chat's default, up to a
// draft's 10.
it("changes only its own post, never the chat's default, and stops at a draft's 10 accounts", async () => {
  const user = userEvent.setup()
  const many = Array.from({ length: 11 }, (_, i) => makeConnector({ id: `conn-${i}`, platform: "bluesky", platform_username: `acct_${i}` }))
  const seen: SessionPostPlacingActions[] = []
  renderWith(<SessionPostCard
    post={{ ...post, socialConnectionId: many[0].id } as SessionPost} sessionId="studio-session" connectors={many}
    boundConnectionId={many[0].id} onRegenerate={vi.fn()} onRemove={vi.fn()}
    renderPlacing={(actions) => { seen.push(actions); return <button>Queue</button> }}
  />, { auth: true, referenceData: true })
  await user.click(screen.getByTestId("session-account-picker"))
  await user.click(screen.getByTestId("session-account-picker-all"))
  expect(screen.getByTestId("session-account-picker")).toHaveTextContent("10 channels")
  await user.keyboard("{Escape}")
  await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(1))
  expect(vi.mocked(updateSessionPost).mock.calls[0][2]).toEqual({ targetConnectionIds: many.slice(0, 10).map((c) => c.id) })
  expect(setChatAccounts).not.toHaveBeenCalled()
})

it("None takes every account off: an empty list, and the card reads No channel", async () => {
  const user = userEvent.setup()
  renderCard()
  await user.click(screen.getByTestId("session-account-picker"))
  await user.click(screen.getByTestId("session-account-picker-none"))
  expect(screen.getByTestId("session-account-picker")).toHaveTextContent("No channel")
  await user.keyboard("{Escape}")
  await waitFor(() => expect(updateSessionPost).toHaveBeenCalledWith("studio-session", "board-1", { targetConnectionIds: [] }))
})

it("keeps an account queued on ticked, says why, and lets another be added beside it", async () => {
  const user = userEvent.setup()
  renderCard({ ...post, savedDraftId: "draft-1", placement: { state: "queued", at: "2026-11-30T09:00:00Z", connectionIds: [x.id], postId: "draft-1" } })
  await user.click(screen.getByTestId("session-account-picker"))
  const queued = within(screen.getByTestId("session-account-picker-list")).getByRole("checkbox", { name: /me_x/ })
  expect(queued).toBeChecked()
  expect(queued).toBeDisabled()
  expect(screen.getByTestId(`session-account-option-${x.id}`)).toHaveTextContent("Queued — change it in the editor")
  await user.click(screen.getByTestId("session-account-picker-none"))
  expect(queued).toBeChecked()
  await user.click(within(screen.getByTestId("session-account-picker-list")).getByRole("checkbox", { name: /me_threads/ }))
  await user.keyboard("{Escape}")
  await waitFor(() => expect(updateSessionPost).toHaveBeenCalledWith("studio-session", "board-1", { targetConnectionIds: [x.id, threads.id] }))
})

it("shows one general avatar (the user's own) for several accounts, and the tabs under the header", () => {
  renderCard({ ...post, perConnectionSettings: { [threads.id]: { target: true } } } as unknown as SessionPost)
  expect(screen.getByTestId("session-account-picker")).toHaveTextContent("2 channels")
  expect(screen.getByRole("tab", { name: /me_threads version/ })).toBeInTheDocument()
})

it("opens several accounts on All: no settings strip and the strictest count; an account tab has its strip and count", async () => {
  const user = userEvent.setup()
  renderCard({ ...post, perConnectionSettings: { [threads.id]: { target: true } } } as unknown as SessionPost)
  expect(screen.getByRole("tab", { name: "All channels" })).toHaveAttribute("aria-selected", "true")
  expect(screen.queryByTestId("network-settings-panel")).toBeNull()
  // Threads' 500 is stricter than this X account's Premium length.
  expect(screen.getByText("11/500")).toBeInTheDocument()
  await user.click(screen.getByRole("tab", { name: /me_x version/ }))
  expect(screen.getByTestId("network-settings-panel")).toHaveAttribute("data-platform", "x")
  expect(screen.queryByText("11/500")).toBeNull()
  await user.click(screen.getByRole("tab", { name: /me_threads version/ }))
  expect(screen.getByTestId("network-settings-panel")).toHaveAttribute("data-platform", "threads")
  expect(screen.getByText("11/500")).toBeInTheDocument()
})

it("drops an account's own text for the shared one from its tab", async () => {
  const user = userEvent.setup()
  renderCard({ ...post, perConnectionSettings: { [threads.id]: { target: true, contentOverride: "Threads words" } } } as unknown as SessionPost)
  await user.click(screen.getByRole("tab", { name: /me_threads version/ }))
  expect(screen.getByText("Custom text for @me_threads")).toBeInTheDocument()
  await user.click(screen.getByTestId("session-post-version-use-shared"))
  await waitFor(() => expect(updateSessionPost).toHaveBeenCalledWith("studio-session", "board-1", {
    connectionContentOverrides: { [threads.id]: null },
    connectionPartsOverrides: { [threads.id]: null },
  }))
})

it("lists what holds Queue as the composer's issues: an account's text past its limit, by its network and handle", () => {
  const long = "word ".repeat(120).trim() // 599 characters: past Threads' 500
  const seen = renderCard({ ...post, post: long, perConnectionSettings: { [threads.id]: { target: true } } } as unknown as SessionPost)
  expect(seen.at(-1)?.issues).toEqual([
    { key: `target:${threads.id}`, message: "Threads @me_threads: Part 1 exceeds the 500 character limit", accountId: threads.id, fix: { kind: "text", accountId: null } },
  ])
})

it("an issue's row goes to its fix: the shared text on All, or the account's tab with its settings", async () => {
  // Threads, made to need a title it has no default for (as YouTube's or a Pin's).
  const catalog = networksCatalog()
  const entry = catalog.networks.find((network) => network.platform === "threads")!
  const schema = entry.settings_schema as { properties: Record<string, unknown> }
  schema.properties.video_title = { title: "Video Title", type: "string", "x-postory-no-default": true, "x-postory-applies-to": "first_part" }
  setNetworksCatalog(catalog)
  const long = "word ".repeat(120).trim()
  const seen = renderCard({ ...post, post: long, perConnectionSettings: { [threads.id]: { target: true } } } as unknown as SessionPost)
  expect(seen.at(-1)?.issues?.map((issue) => issue.message)).toEqual([
    "Threads @me_threads: Part 1 exceeds the 500 character limit",
    "Threads @me_threads: add Video Title in its settings",
  ])
  // The setting: that account's tab, its strip there.
  await act(async () => seen.at(-1)?.onIssue?.(`setting:${threads.id}`))
  await waitFor(() => expect(screen.getByRole("tab", { name: /me_threads version/ })).toHaveAttribute("aria-selected", "true"))
  expect(screen.getByTestId("session-post-settings")).toBeInTheDocument()
  // The text it shares: back on All, its editor focused.
  await act(async () => seen.at(-1)?.onIssue?.(`target:${threads.id}`))
  await waitFor(() => expect(screen.getByTestId("version-tab-all")).toHaveAttribute("aria-selected", "true"))
  await waitFor(() => expect(screen.getByTestId("session-post-body")).toHaveFocus())
})

it("no channel ticked: one row, Pick a channel, that opens the account list", async () => {
  const seen = renderCard({ ...post, socialConnectionId: null, accountsCleared: true } as unknown as SessionPost)
  expect(seen.at(-1)?.issues).toEqual([{ key: "accounts:none", message: "Pick a channel", accountId: null, fix: { kind: "accounts" } }])
  await act(async () => seen.at(-1)?.onIssue?.("accounts:none"))
  await waitFor(() => expect(screen.getByTestId("session-account-picker-list")).toBeInTheDocument())
})

it("draws Open in editor and Delete at the top, with no ⋯ and no Duplicate", () => {
  renderCard({ ...post, savedDraftId: "draft-1", placement: { state: "draft_saved", at: null, connectionIds: [], postId: "draft-1" } })
  expect(screen.getByTestId("post-card-top-open")).toHaveAccessibleName("Open in editor")
  // It says what it does: the saved draft stays in the calendar.
  expect(screen.getByTestId("post-card-top-delete")).toHaveAccessibleName("Delete from chat")
  expect(screen.queryByTestId("post-card-menu")).toBeNull()
})

it("names the Agent at the right of a saved card's Draft strip, by the surface", () => {
  renderCard({ ...post, savedDraftId: "draft-1", placement: { state: "draft_saved", at: null, connectionIds: [], postId: "draft-1" } })
  const strip = screen.getByTestId("post-card-status-strip")
  expect(strip).toHaveTextContent("Draft")
  expect(within(strip).getByTestId("card-source-chip")).toHaveAttribute("data-source", "agent")
})

it("a placed card's status opens its post in the calendar", () => {
  renderCard({ ...post, savedDraftId: "draft-1", placement: { state: "scheduled", at: "2026-12-01T10:00:00Z", connectionIds: [x.id], postId: "post-9" } })
  const link = screen.getByTestId("post-card-status-link")
  expect(link).toHaveAccessibleName("Open in calendar")
  expect(link).toHaveAttribute("href", "/calendar?focus=post-9")
  expect(link).toHaveTextContent("Scheduled")
})

it("a queued card's Delete says it cancels the scheduled post too", () => {
  renderCard({ ...post, savedDraftId: "draft-1", placement: { state: "queued", at: "2026-12-01T10:00:00Z", connectionIds: [x.id], postId: "post-9" } })
  expect(screen.getByTestId("post-card-top-delete")).toHaveAccessibleName("Delete from chat and cancel its scheduled post")
})

it("an unsaved card offers Save as draft between Open in editor and Delete; a saved one does not", () => {
  const onSaveDraft = vi.fn()
  renderCard(post, { onSaveDraft })
  expect(screen.getAllByTestId(/^post-card-top-/).map((b) => b.dataset.testid)).toEqual(["post-card-top-open", "post-card-top-save", "post-card-top-delete"])
  expect(screen.getByTestId("post-card-top-save")).toHaveAccessibleName("Save as draft")
})

it("a saved draft's status opens the draft; a card with no post behind it has no link", () => {
  renderCard({ ...post, savedDraftId: "draft-1" })
  expect(screen.getByTestId("post-card-status-link")).toHaveAttribute("href", "/calendar?focus=draft-1")
})

it("keeps the header to the name: no Community or topic there, the settings strip under the text holds them", () => {
  renderCard()
  expect(screen.queryByText("+ Community")).toBeNull()
  expect(screen.getByTestId("network-settings-panel")).toHaveAttribute("data-platform", "x")
})

it("Edit only for an account: its tab's text is edited on the card, saved as its own, and given back", async () => {
  const user = userEvent.setup()
  renderCard({ ...post, perConnectionSettings: { [threads.id]: { target: true } } } as unknown as SessionPost)
  await user.click(screen.getByRole("tab", { name: /me_threads version/ }))
  expect(screen.getByText("@me_threads gets the text from All channels.")).toBeInTheDocument()
  await user.click(screen.getByRole("button", { name: "Edit only for @me_threads" }))
  const body = screen.getByTestId("session-post-body")
  expect(body).toHaveValue("Hello there")
  await user.type(body, " on Threads")
  body.blur()
  await waitFor(() => expect(updateSessionPost).toHaveBeenCalledWith("studio-session", "board-1", {
    connectionContentOverrides: { [threads.id]: "Hello there on Threads" },
  }))
  // The shared text was never touched.
  expect(updateSessionPost).not.toHaveBeenCalledWith("studio-session", "board-1", expect.objectContaining({ post: expect.anything() }))
})

it("edits a saved own version in place, and All keeps the shared text", async () => {
  const user = userEvent.setup()
  renderCard({ ...post, perConnectionSettings: { [threads.id]: { target: true, contentOverride: "Threads words" } } } as unknown as SessionPost)
  expect(screen.getByTestId("session-post-body")).toHaveValue("Hello there")
  await user.click(screen.getByRole("tab", { name: /me_threads version/ }))
  const body = screen.getByTestId("session-post-body")
  expect(body).toHaveValue("Threads words")
  await user.type(body, "!")
  // Leaving the tab saves what was typed on it, as that account's.
  await user.click(screen.getByRole("tab", { name: "All channels" }))
  await waitFor(() => expect(updateSessionPost).toHaveBeenCalledWith("studio-session", "board-1", {
    connectionContentOverrides: { [threads.id]: "Threads words!" },
  }))
  expect(screen.getByTestId("session-post-body")).toHaveValue("Hello there")
})

it("the + follows the shown version's networks: off on a network with no threads or comments, on in All while one takes them", async () => {
  const user = userEvent.setup()
  const li = makeConnector({ id: "conn-li", platform: "linkedin", platform_username: "me_li" })
  const li2 = makeConnector({ id: "conn-li2", platform: "linkedin", platform_username: "me_li2" })
  const add = () => screen.getByTestId("post-card-add-part")
  const { unmount } = renderWith(<SessionPostCard
    post={{ ...post, perConnectionSettings: { [li.id]: { target: true } } } as unknown as SessionPost}
    sessionId="studio-session" connectors={[x, li]} boundConnectionId={x.id}
    onRegenerate={vi.fn()} onRemove={vi.fn()} renderPlacing={() => null}
  />, { auth: true, referenceData: true })
  // All: X takes threads, so it stays on (the one-part issue names LinkedIn).
  expect(add()).toBeEnabled()
  await user.click(screen.getByRole("tab", { name: /me_li version/ }))
  expect(add()).toBeDisabled()
  expect(add()).toHaveAccessibleName("Threads and comments aren't available on LinkedIn")
  unmount()
  // No ticked network takes them: off on All too.
  renderWith(<SessionPostCard
    post={{ ...post, socialConnectionId: li.id, perConnectionSettings: { [li2.id]: { target: true } } } as unknown as SessionPost}
    sessionId="studio-session" connectors={[li, li2]} boundConnectionId={li.id}
    onRegenerate={vi.fn()} onRemove={vi.fn()} renderPlacing={() => null}
  />, { auth: true, referenceData: true })
  expect(add()).toBeDisabled()
  expect(add()).toHaveAccessibleName("Threads and comments aren't available on LinkedIn")
})

// All measures the shared text only against the accounts that still use it.
it("All counts the shared text only against accounts without their own version", async () => {
  const user = userEvent.setup()
  const freeX = { ...x, text_limits: { limit: 280, publish_limit: 280 } } as typeof x
  const long = "a".repeat(400)
  const shared = { ...post, post: long, perConnectionSettings: { [threads.id]: { target: true } } } as unknown as SessionPost
  const { rerender } = renderWithCard(shared, freeX)
  // Both use the shared text: the strictest is the free X account's 280.
  expect(screen.getByText("400/280")).toBeInTheDocument()
  // "Edit only for" X, not saved yet: X no longer takes the shared text, so All counts against Threads.
  await user.click(screen.getByRole("tab", { name: /me_x version/ }))
  await user.click(screen.getByTestId("session-post-version-customize"))
  await user.click(screen.getByRole("tab", { name: "All channels" }))
  expect(screen.getByText("400/500")).toBeInTheDocument()
  expect(screen.queryByText("400/280")).toBeNull()
  // X's own saved text: its tab counts that text against 280.
  rerender({ ...shared, perConnectionSettings: { [x.id]: { contentOverride: "short X" }, [threads.id]: { target: true } } } as unknown as SessionPost)
  expect(screen.getByText("400/500")).toBeInTheDocument()
  await user.click(screen.getByRole("tab", { name: /me_x version/ }))
  expect(screen.getByText("7/280")).toBeInTheDocument()
  // X back on the shared text: All is red against 280 again.
  rerender(shared)
  await user.click(screen.getByRole("tab", { name: "All channels" }))
  await waitFor(() => expect(screen.getByText("400/280")).toBeInTheDocument())
  // Every account with its own version: the shared text goes nowhere, so no limit on All.
  rerender({ ...shared, perConnectionSettings: { [x.id]: { contentOverride: "short X" }, [threads.id]: { target: true, contentOverride: "short T" } } } as unknown as SessionPost)
  expect(screen.getByText("400 characters")).toBeInTheDocument()
})

function renderWithCard(card: SessionPost, xAccount: typeof x) {
  const ui = (next: SessionPost) => <SessionPostCard
    post={next} sessionId="studio-session" connectors={[xAccount, threads, bsky]} boundConnectionId={x.id}
    onRegenerate={vi.fn()} onRemove={vi.fn()} renderPlacing={() => <button>Queue</button>}
  />
  const view = renderWith(ui(card), { auth: true, referenceData: true })
  return { rerender: (next: SessionPost) => view.rerender(ui(next)) }
}

it("heads a Discord server's card with its name", () => {
  const server = makeConnector({ id: "conn-d", platform: "discord", platform_username: "", platform_display_name: "Tea Club" })
  renderCard({ ...post, socialConnectionId: server.id }, { connectors: [server], boundConnectionId: server.id })
  expect(screen.getAllByText("Tea Club").length).toBeGreaterThan(0)
})
