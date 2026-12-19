/**
 * An opened scheduled post while its deliveries are still being
 * read: its saved channels show ticked but pending (no action), only they are
 * counted, and the primary is labelled by the post's state ("Update"), not
 * "Schedule" with nothing ticked.
 */
import { vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
// The delivery read never answers: the composer stays in its loading state.
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(() => new Promise(() => {})),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

import { CreatePostModal } from "@/components/post/CreatePostModal"
import { makeBlueskyConnector, makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { screen, waitFor } from "@/test/render"

const x = makeXConnector({ platform_username: "alice" })
const threads = makeThreadsConnector({ platform_username: "bob" })
const bluesky = makeBlueskyConnector({ platform_username: "carol.bsky.social" })
const channel = (handle: string) => screen.getByRole("button", { name: new RegExp(`^@${handle} · `) })

describe("a scheduled post whose deliveries are still loading", () => {
  it("shows its own channels ticked but pending, counts only them and offers Update", async () => {
    const post = makePost({
      content: "Test tweet v2", status: "scheduled", socialConnectionId: threads.id,
      perConnectionSettings: { [x.id]: { target: true } },
    })
    renderWith(
      <CreatePostModal
        open onOpenChange={vi.fn()} connectors={[x, threads, bluesky]} filterConnectionId={null}
        onPostCreated={vi.fn()} initialPost={post} initialScheduledPosts={undefined}
      />,
      { auth: true, referenceData: true },
    )

    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-busy", "true"))
    for (const handle of ["alice", "bob"]) {
      expect(channel(handle)).toHaveAttribute("aria-pressed", "true")
      expect(channel(handle)).toBeDisabled()
    }
    expect(channel("carol.bsky.social")).toHaveAttribute("aria-pressed", "false")
    expect(screen.queryByTestId("composer-channels-hint")).not.toBeInTheDocument()
    expect(screen.getAllByTestId("network-counter")).toHaveLength(2)
    expect(screen.getByTestId("composer-primary")).toHaveTextContent("Update")
    expect(screen.getByTestId("composer-primary")).toBeDisabled()
  })
})
