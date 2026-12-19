/**
 * (qa walk of the chat card): a text save bound to the tab it was typed on, a sent
 * version's settings locked like its text, and Ghost turned on in the strip shutting Add media and
 * the "+" before its save lands.
 */
import { act, fireEvent, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, expect, it, vi } from "vitest"
import { makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { renderWith } from "@/test/render/providers"
import { updateSessionPost } from "@/services/sessions"
import type { SessionDetail, SessionPost } from "@/types/session"
import type { ComposerPlatformSettings } from "./useComposerPlatformSettings"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  getPost: vi.fn(async () => { throw new Error("not needed") }),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/sessions", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/sessions")>(),
  updateSessionPost: vi.fn(async () => ({ posts: [] }) as unknown as SessionDetail),
}))
// The strip's props, as the card hands them (its own fields are NetworkSettingsPanel's tests).
const panel: { disabled?: boolean; onEdit?: (id: string, s: ComposerPlatformSettings | null) => void } = {}
vi.mock("./SessionPostSettingsPanel", async (importOriginal) => ({
  ...await importOriginal<typeof import("./SessionPostSettingsPanel")>(),
  SessionPostSettingsPanel: (props: typeof panel) => {
    panel.disabled = props.disabled
    panel.onEdit = props.onEdit
    return <div data-testid="session-post-settings" />
  },
}))

const x = makeXConnector({ id: "conn-x", platform_username: "me_x" })
const threads = makeThreadsConnector({ id: "conn-threads", platform_username: "me_threads" })
const post = {
  id: "board-1", post: "Shared text", parts: null, isThread: false, model: null,
  dbPostId: "shadow-1", socialConnectionId: x.id,
  perConnectionSettings: { [threads.id]: { target: true, contentOverride: "Threads own" } },
  topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
} as unknown as SessionPost

function renderCard(card: SessionPost = post, connectors = [x, threads]) {
  renderWith(<SessionPostCard
    post={card} sessionId="studio-session" connectors={connectors} boundConnectionId={connectors[0].id}
    onRegenerate={vi.fn()} onRemove={vi.fn()}
  />, { auth: true, referenceData: true })
}

beforeEach(() => {
  vi.mocked(updateSessionPost).mockClear()
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(css as { escape?: (value: string) => string }).escape ??= (value) => value
  ;(globalThis as { CSS?: unknown }).CSS = css
})

it("saves Threads' text as Threads', holds typing while the switch saves, then saves All's as the shared text", async () => {
  const user = userEvent.setup()
  renderCard()
  await user.click(screen.getByRole("tab", { name: "@me_threads version, draft" }))
  const body = () => screen.getByTestId("session-post-body") as HTMLTextAreaElement
  expect(body()).toHaveValue("Threads own")

  let land: (value: SessionDetail) => void = () => {}
  vi.mocked(updateSessionPost).mockImplementationOnce(() => new Promise((resolve) => { land = resolve }))
  fireEvent.change(body(), { target: { value: "Threads edited" } })
  await user.click(screen.getByRole("tab", { name: "All channels" }))
  // The Threads save is on its way: the box shows Threads still and takes no typing.
  expect(body()).toHaveAttribute("readonly")
  await act(async () => land({ posts: [] } as unknown as SessionDetail))
  await waitFor(() => expect(screen.getByRole("tab", { name: "All channels" })).toHaveAttribute("aria-selected", "true"))
  expect(body()).not.toHaveAttribute("readonly")

  fireEvent.change(body(), { target: { value: "Shared edited" } })
  fireEvent.blur(body())
  await waitFor(() => expect(updateSessionPost).toHaveBeenCalledTimes(2))
  expect(vi.mocked(updateSessionPost).mock.calls[0][2]).toEqual({ connectionContentOverrides: { [threads.id]: "Threads edited" } })
  expect(vi.mocked(updateSessionPost).mock.calls[1][2]).toEqual({ post: "Shared edited" })
})

it("locks a sent version's settings as its text, and leaves a draft version's open", async () => {
  const user = userEvent.setup()
  const published = { ...post, placement: { state: "published", at: null, connectionIds: [threads.id], postId: "d1" } } as SessionPost
  renderCard(published)
  await user.click(screen.getByRole("tab", { name: "@me_threads version, published" }))
  expect(panel.disabled).toBe(true)
  await user.click(screen.getByRole("tab", { name: "@me_x version, draft" }))
  expect(panel.disabled).toBe(false)
})

it("names a publishing version publishing, never queued", () => {
  const publishing = { ...post, placement: { state: "publishing", at: null, connectionIds: [threads.id], postId: "d1" } } as SessionPost
  renderCard(publishing)
  expect(screen.getByRole("tab", { name: "@me_threads version, publishing" })).toBeInTheDocument()
})

it("shuts Add media and the + as soon as Ghost is turned on in the strip, before its save", () => {
  const solo = { ...post, socialConnectionId: threads.id, perConnectionSettings: {} } as unknown as SessionPost
  renderCard(solo, [threads])
  expect(screen.getByTestId("composer-media-menu")).toBeEnabled()
  act(() => panel.onEdit?.(threads.id, { topicTag: null, communityId: null, shareWithFollowers: true, isGhost: true, networkSettings: {} }))
  expect(screen.getByTestId("composer-media-menu")).toBeDisabled()
  expect(screen.getByTestId("post-card-add-part")).toBeDisabled()
  // Saved (or its save failed): the card reads the post again.
  act(() => panel.onEdit?.(threads.id, null))
  expect(screen.getByTestId("composer-media-menu")).toBeEnabled()
})
