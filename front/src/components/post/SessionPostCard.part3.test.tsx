/**
 * The real card, its post as the server sends it — a chat edit that changed the shared text and an
 * account's own version says no "keeps its own text"; a hand edit of the shared text on All still does.
 */
import { useState } from "react"
import { act, fireEvent, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { expect, it, vi } from "vitest"
import { makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { renderWith } from "@/test/render/providers"
import { updateSessionPost } from "@/services/sessions"
import type { SessionDetail, SessionPost } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  getPost: vi.fn(async () => { throw new Error("not needed") }),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/sessions", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/sessions")>(),
  updateSessionPost: vi.fn(),
  getSession: vi.fn(async () => ({ posts: [] }) as unknown as SessionDetail),
}))

const x = makeXConnector({ id: "conn-x", platform_username: "me_x" })
const threads = makeThreadsConnector({ id: "conn-threads", platform_username: "me_threads" })
const at = (shared: string, own: string[]) => ({
  id: "board-1", post: shared, parts: null, isThread: false, model: null,
  dbPostId: "shadow-1", socialConnectionId: threads.id,
  perConnectionSettings: { [threads.id]: {}, [x.id]: { target: true, partsOverride: own } },
  topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
}) as unknown as SessionPost

const line = () => screen.queryByTestId("session-post-version-stale-all")

it("a chat edit of both texts says nothing; a hand edit of the shared text alone names the account", async () => {
  let server: (post: SessionPost) => void = () => {}
  function Chat() {
    const [post, setPost] = useState(at("An intentionally slow step.", ["An intentionally", "slow step."]))
    server = setPost
    return (
      <SessionPostCard
        post={post} sessionId="studio-session" connectors={[x, threads]} boundConnectionId={threads.id}
        onRegenerate={vi.fn()} onRemove={vi.fn()} onPostUpdate={(session) => setPost(session.posts[0])}
      />
    )
  }
  renderWith(<Chat />, { auth: true, referenceData: true })
  expect(line()).toBeNull()

  act(() => server(at("A deliberately slow step.", ["A deliberately", "slow step."])))
  expect(screen.getByDisplayValue("A deliberately slow step.")).toBeInTheDocument()
  expect(line()).toBeNull()

  vi.mocked(updateSessionPost).mockResolvedValue({
    posts: [at("A typed step.", ["A deliberately", "slow step."])],
  } as unknown as SessionDetail)
  const box = screen.getByDisplayValue("A deliberately slow step.")
  await userEvent.click(box)
  fireEvent.change(box, { target: { value: "A typed step." } })
  fireEvent.blur(box)
  expect(await screen.findByTestId("session-post-version-stale-all")).toHaveTextContent("@me_x keeps its own text, so this change isn't there.")
  expect(vi.mocked(updateSessionPost).mock.calls.map((call) => call[2])).toEqual([{ post: "A typed step." }])
})
