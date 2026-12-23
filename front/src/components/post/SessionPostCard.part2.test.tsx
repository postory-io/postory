/**
 * The card around an account's own version being edited as parts — Queue, Save as draft and
 * Open in editor save it first, the "+" adds to it alone, its media is the shared text's, its numbers are
 * what is typed.
 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, expect, it, vi } from "vitest"
import { makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { stubClipboard } from "@/test/fakes/browser"
import { renderWith } from "@/test/render/providers"
import { updateSessionPost } from "@/services/sessions"
import type { SessionDetail, SessionPost, SessionPostPlacingActions } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  getPost: vi.fn(async () => { throw new Error("not needed") }),
  createPostFromSession: vi.fn(async () => ({ post: { id: "draft-1", content: "A.", segments: [], media: [] } })),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/sessions", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/sessions")>(),
  updateSessionPost: vi.fn(async () => ({ posts: [] }) as unknown as SessionDetail),
  getSession: vi.fn(async () => ({ posts: [] }) as unknown as SessionDetail),
}))
vi.mock("@/components/post/CreatePostModal", () => ({
  CreatePostModal: (props: { initialCopyConnectionId?: string; initialActiveConnectionId?: string; initialScheduleAll?: boolean }) => (
    <div data-testid="modal" data-pick-time={String(!!props.initialScheduleAll)} data-copy={props.initialCopyConnectionId ?? "none"} data-active={props.initialActiveConnectionId ?? "none"} />
  ),
}))

const x = makeXConnector({ id: "conn-x", platform_username: "me_x" })
const threads = makeThreadsConnector({ id: "conn-threads", platform_username: "me_threads" })
const thread = {
  id: "board-1", post: "A.", parts: ["A.", "B."], isThread: true, model: null,
  dbPostId: "shadow-1", socialConnectionId: x.id,
  perConnectionSettings: { [x.id]: { partsOverride: ["X one.", "X two."] }, [threads.id]: { target: true } },
  topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
} as unknown as SessionPost
const onePost = {
  ...thread, post: "Shared.", parts: null, isThread: false,
  perConnectionSettings: { [threads.id]: { target: true, contentOverride: "Threads own" } },
} as unknown as SessionPost

function renderCard(card: SessionPost = thread, extra: Record<string, unknown> = {}) {
  const seen: SessionPostPlacingActions[] = []
  renderWith(<SessionPostCard
    post={card} sessionId="studio-session" connectors={[x, threads]} boundConnectionId={x.id}
    onRegenerate={vi.fn()} onRemove={vi.fn()}
    renderPlacing={(actions) => { seen.push(actions); return <button>Queue</button> }}
    {...extra}
  />, { auth: true, referenceData: true })
  return seen
}
const openTab = (name: RegExp) => userEvent.click(screen.getByRole("tab", { name }))
const boxes = () => within(screen.getByTestId("session-post-version-text")).getAllByRole("textbox")
const type = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } })
const asParts = (...texts: string[]) => texts.map((content) => ({ content }))
const saves = () => vi.mocked(updateSessionPost).mock.calls.map((call) => call[2])

beforeEach(() => {
  vi.mocked(updateSessionPost).mockReset().mockResolvedValue({ posts: [] } as unknown as SessionDetail)
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(css as { escape?: (value: string) => string }).escape ??= (value) => value
  ;(globalThis as { CSS?: unknown }).CSS = css
})

it("Queue and Save as draft wait for the open version's save, and stop when it fails", async () => {
  const seen = renderCard()
  await openTab(/me_x/)
  type(boxes()[1], "X two typed.")
  let land: () => void = () => {}
  vi.mocked(updateSessionPost).mockImplementationOnce(() => new Promise((resolve) => { land = () => resolve({ posts: [] } as unknown as SessionDetail) }))
  let done: boolean | undefined
  void seen.at(-1)!.flush().then((ok) => { done = ok })
  await waitFor(() => expect(saves()).toEqual([{ connectionPartsOverrides: { [x.id]: asParts("X one.", "X two typed.") } }]))
  expect(done).toBeUndefined()
  land()
  await waitFor(() => expect(done).toBe(true))

  type(boxes()[1], "X two again.")
  vi.mocked(updateSessionPost).mockRejectedValueOnce(new Error("down"))
  expect(await seen.at(-1)!.flush()).toBe(false)
  expect(boxes()[1]).toHaveValue("X two again.")
})

it("Open in editor saves the open version first and opens on that account's tab, its plan untouched", async () => {
  renderCard()
  await openTab(/me_x/)
  type(boxes()[0], "X one typed.")
  fireEvent.click(screen.getByRole("button", { name: "Open in editor" }))
  const modal = await screen.findByTestId("modal")
  expect(saves()[0]).toEqual({ connectionPartsOverrides: { [x.id]: asParts("X one typed.", "X two.") } })
  expect(modal).toHaveAttribute("data-copy", x.id)
  expect(modal).toHaveAttribute("data-active", "none")
  // On the text: the date and time picker is Pick a time…'s.
  expect(modal).toHaveAttribute("data-pick-time", "false")
})

it("the + adds a part to the shown version alone; an inherited tab's is off, saying why", async () => {
  renderCard()
  await openTab(/me_x/)
  await userEvent.click(screen.getByTestId("post-card-add-part"))
  expect(boxes()).toHaveLength(3)
  type(boxes()[2], "X three.")
  await openTab(/me_threads/)
  await waitFor(() => expect(saves()).toEqual([{ connectionPartsOverrides: { [x.id]: asParts("X one.", "X two.", "X three.") } }]))
  const plus = screen.getByTestId("post-card-add-part")
  expect(plus).toBeDisabled()
  expect(plus).toHaveAccessibleName("@me_threads gets the text from All channels.")
  // All's own thread still has two parts and nothing of it was saved.
  await openTab(/All channels/)
  expect(screen.getByTestId("session-post-card")).toHaveTextContent("Thread · 2 parts")
  expect(screen.getByTestId("session-post-card")).not.toHaveTextContent("X three.")
  expect(saves()).toHaveLength(1)
})

it("a one-post card's own text becomes that account's parts from its +", async () => {
  renderCard(onePost)
  await openTab(/me_threads/)
  fireEvent.change(screen.getByDisplayValue("Threads own"), { target: { value: "Threads typed" } })
  await userEvent.click(screen.getByTestId("post-card-add-part"))
  await waitFor(() => expect(boxes()).toHaveLength(2))
  expect(saves()).toEqual([{ connectionContentOverrides: { [threads.id]: "Threads typed" } }])
  expect(boxes()[0]).toHaveValue("Threads typed")
  type(boxes()[1], "Second")
  await openTab(/All channels/)
  await waitFor(() => expect(saves().at(-1)).toEqual({ connectionPartsOverrides: { [threads.id]: asParts("Threads typed", "Second") } }))
  expect(screen.getByDisplayValue("Shared.")).toBeInTheDocument()
})

it("a one-post card's account tab has Media off with the composer's reason", async () => {
  renderCard(onePost)
  expect(screen.getByRole("button", { name: /media/i })).toBeEnabled()
  await openTab(/me_threads/)
  for (const button of screen.getAllByRole("button", { name: /media/i })) expect(button).toBeDisabled()
})

it("the part count and Copy follow what is typed on the version", async () => {
  renderCard()
  await openTab(/me_x/)
  expect(screen.getByTestId("session-post-card")).toHaveTextContent("Thread · 2 parts")
  await userEvent.click(screen.getByTestId("post-card-add-part"))
  type(boxes()[2], "X three.")
  expect(screen.getByTestId("session-post-card")).toHaveTextContent("Thread · 3 parts")
  const clipboard = stubClipboard()
  await userEvent.click(screen.getByTestId("post-card-copy"))
  expect(clipboard.writeText).toHaveBeenLastCalledWith("X one.\n\nX two.\n\nX three.")
})

it("the notice over the limit follows a version's part as typed, before any save", async () => {
  renderCard()
  await openTab(/me_x/)
  expect(screen.queryByTestId("post-over-limit-notice")).toBeNull()
  type(boxes()[1], "x".repeat(300))
  expect(await screen.findByText(/over/i)).toBeInTheDocument()
  expect(saves()).toEqual([])
})

it("while the agent runs an own version is shown and not typed in", async () => {
  renderCard(thread, { isProcessing: true })
  await openTab(/me_x/)
  expect(boxes()[0]).toBeDisabled()
  expect(boxes()[0]).toHaveValue("X one.")
})
