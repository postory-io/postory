/**
 * The composer blocks what a selected network does not take,
 * from its catalog entry alone (LinkedIn: no first comment, no thread parts):
 * the control is off with the reason when no account takes it, and a
 * note names the account that won't get it when some do.
 */
import { vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))

import { CreatePostModal } from "@/components/post/CreatePostModal"
import { makeLinkedInConnector, makeXConnector } from "@/test/factories/connectors"
import { makePost, makePostSegment } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { act, screen, userEvent } from "@/test/render"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"

const x = makeXConnector({ id: "x-1", platform_username: "alice" })
const linkedin = makeLinkedInConnector({ id: "li-1", platform_username: "Alice Smith" })
const linkedin2 = makeLinkedInConnector({ id: "li-2", platform_username: "Bob Jones" })

function openModal(connectors: ConnectorResponse[], initialPost: Post) {
  return renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={connectors} filterConnectionId={null}
      onPostCreated={vi.fn()} initialPost={initialPost} initialScheduledPosts={[]}
    />,
    { auth: true, referenceData: true },
  )
}

const planRead = () => act(async () => {})

/** A channel by its name as the bar shows it: a LinkedIn member bare (the catalog's handle_prefix). */
async function pick(user: ReturnType<typeof userEvent.setup>, handle: string) {
  const avatar = screen.getByRole("button", { name: new RegExp(`^${handle} · `) })
  if (avatar.getAttribute("aria-pressed") !== "true") await user.click(avatar)
}

describe("the first comment", () => {
  it("offers no way to start one: a new comment is a part", async () => {
    openModal([linkedin], makePost({ content: "hello", socialConnectionId: linkedin.id }))
    await planRead()
    expect(screen.queryByTestId("first-comment-add")).not.toBeInTheDocument()
    // A disabled button takes no focus or tap: the reasons are on the page too.
    expect(screen.getByTestId("composer-closed-reasons")).toHaveTextContent(
      /^Threads and comments aren't available on LinkedInLinkedIn doesn't allow an Auto-plug reply$/,
    )
  })

  it("a stored one on a LinkedIn-only post says it can't go, and how to save", async () => {
    openModal([linkedin], makePost({ content: "hello", socialConnectionId: linkedin.id, firstComment: "Link inside" }))
    await planRead()
    expect(screen.getByTestId("first-comment-refused")).toHaveTextContent(
      /^LinkedIn doesn't allow a first comment\. Remove it to save\.$/,
    )
  })

  it("keeps Auto-plug off for a LinkedIn-only post, and on for X", async () => {
    openModal([linkedin], makePost({ content: "hello", socialConnectionId: linkedin.id }))
    await planRead()
    const add = screen.getByTestId("auto-plug-add")
    expect(add).toBeDisabled()
    expect(add).toHaveAccessibleDescription("LinkedIn doesn't allow an Auto-plug reply")
  })

  it("opens Auto-plug for an X post with its defaults", async () => {
    const user = userEvent.setup({ delay: null })
    openModal([x], makePost({ content: "hello", socialConnectionId: x.id }))
    await planRead()
    await user.click(screen.getByTestId("auto-plug-add"))
    expect(screen.getByTestId("auto-plug-likes")).toHaveValue(10)
    expect(screen.getByTestId("auto-plug-window")).toHaveTextContent("24 hours")
  })

  it("a stored one on X and LinkedIn names LinkedIn as the one that won't get it", async () => {
    const user = userEvent.setup({ delay: null })
    openModal([x, linkedin], makePost({ content: "hello", socialConnectionId: x.id, firstComment: "Link inside" }))
    await planRead()
    await pick(user, "Alice Smith")
    expect(screen.queryByTestId("composer-closed-reasons")).not.toBeInTheDocument()
    expect(screen.getByTestId("first-comment-partial")).toHaveTextContent(/^LinkedIn won't get the first comment\.$/)
  })
})

describe("thread parts on All channels", () => {
  it("are on for X and LinkedIn, LinkedIn taking part 1 alone, said and never blocked", async () => {
    const user = userEvent.setup({ delay: null })
    openModal([x, linkedin], makePost({
      content: "part one", socialConnectionId: x.id, isThread: true,
      segments: [makePostSegment({ content: "part two" })],
    }))
    await planRead()
    await pick(user, "Alice Smith")
    expect(screen.getByTestId("composer-add-part")).toBeEnabled()
    // (was the block until its own one-part version).
    expect(screen.getByTestId("one-part-note")).toHaveTextContent(/^LinkedIn: only part 1 goes out there\.$/)
    expect(screen.getByRole("tab", { name: /Alice Smith/ })).not.toHaveAccessibleName(/has an issue/)
    expect(screen.getByRole("tab", { name: /@alice/ })).not.toHaveAccessibleName(/has an issue/)
    // LinkedIn's preview is part 1 alone, no block.
    await user.click(screen.getByRole("button", { name: "Preview for Alice Smith on LinkedIn" }))
    expect(screen.queryByTestId("composer-preview-first-only")).not.toBeInTheDocument()
    expect(screen.getByTestId("one-part-note")).toHaveTextContent(/^LinkedIn takes no multi-part posts: only part 1 goes out here\.$/)
  })

  it("LinkedIn's own version starts from part 1 alone, so it can be saved", async () => {
    const user = userEvent.setup({ delay: null })
    openModal([x, linkedin], makePost({
      content: "part one", socialConnectionId: x.id, isThread: true,
      segments: [makePostSegment({ content: "part two" })],
    }))
    await planRead()
    await pick(user, "Alice Smith")
    await user.click(screen.getByRole("tab", { name: /Alice Smith/ }))
    await user.click(screen.getByRole("button", { name: /Edit only for Alice Smith/ }))
    expect(screen.getAllByText("part one")).not.toHaveLength(0)
    expect(screen.queryAllByText("part two")).toHaveLength(0)
    expect(screen.getByRole("tab", { name: /Alice Smith/ })).not.toHaveAccessibleName(/has an issue/)
  })

  it("are off when no selected channel takes them", async () => {
    const user = userEvent.setup({ delay: null })
    openModal([linkedin, linkedin2], makePost({ content: "hello", socialConnectionId: linkedin.id }))
    await planRead()
    await pick(user, "Bob Jones")
    const add = screen.getByTestId("composer-add-part")
    expect(add).toBeDisabled()
    expect(add).toHaveAccessibleDescription("Threads and comments aren't available on LinkedIn")
    expect(screen.getByTestId("composer-closed-reasons")).toHaveTextContent(/^Threads and comments aren't available on LinkedIn/)
  })
})
