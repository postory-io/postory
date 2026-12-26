/**
 * The composer copilot: each one-tap action and thread-mode
 * edit writes the server's answer into the right field — the Original or one
 * account's version, as one text or as thread parts — and Undo puts it back.
 * Asserted on the real request MSW saw and on what the editor then shows.
 */
import { http, HttpResponse } from "msw"
import { describe, expect, it, vi } from "vitest"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { makeBlueskyConnector, makeXConnector } from "@/test/factories/connectors"
import { makePerConnectionSettings, makePost, makePostMedia, makePostSegment } from "@/test/factories/posts"
import { makeScheduledPost } from "@/test/factories/scheduling"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWith } from "@/test/render/providers"
import { fireEvent, screen, userEvent, waitFor } from "@/test/render"
import type { AssistantEditResponse } from "@/services/assistant"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"
import { listPostRows } from "@/services/scheduled-posts"

vi.setConfig({ testTimeout: 30_000 })

function answer(body: Partial<AssistantEditResponse>) {
  server.use(
    http.post(api("/api/assistant/edit"), () => HttpResponse.json({
      reply: "Done.", new_post_text: null, new_parts: null, part_limit: null, parts_over_limit: [], ...body,
    })),
  )
  return captureRequests()
}

// The composer reads its post's rows itself (useComposerPlanRows): here they are
// the rows each test opens it with.
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
function openModal(initialPost: Post, connectors: ConnectorResponse[] = [], rows: ScheduledPost[] = []) {
  vi.mocked(listPostRows).mockResolvedValue([...rows])
  renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={connectors} filterConnectionId={null}
      onPostCreated={vi.fn()} initialPost={initialPost} initialScheduledPosts={rows}
    />,
    { auth: true, referenceData: true },
  )
}

const setup = () => userEvent.setup({ delay: null })
const composer = () => screen.getByPlaceholderText("Write your post...")

async function sentBody(requests: ReturnType<typeof captureRequests>) {
  await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(1))
  const [request] = await requests.matching("/api/assistant/edit")
  return request.jsonBody as Record<string, unknown>
}

function twoAccounts() {
  const x = makeXConnector({ platform_username: "alice" })
  const bsky = makeBlueskyConnector({ platform_username: "bob.bsky.social" })
  const post = makePost({ content: "The original copy.", socialConnectionId: x.id })
  const when = new Date(Date.now() + 48 * 3_600_000).toISOString()
  const rows = [x, bsky].map((connector) =>
    makeScheduledPost({ postId: post.id, socialConnectionId: connector.id, scheduledAt: when }))
  return { x, bsky, post, rows }
}

describe("composer copilot", () => {
  it("Make a thread writes the Original's parts and Undo turns it back into one post", async () => {
    const requests = answer({ reply: "Split it.", new_parts: ["First thought.", "Second thought."] })
    const user = setup()
    openModal(makePost({ content: "First thought. Second thought." }))

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.click(screen.getByRole("button", { name: "Make a thread with AI" }))

    const body = await sentBody(requests)
    expect(body).toMatchObject({ action: "thread", parts: ["First thought. Second thought."] })
    expect(await screen.findByDisplayValue("Second thought.")).toBeInTheDocument()
    expect(composer()).toHaveValue("First thought.")
    // In thread mode the panel stays, and Make a thread can split a part further.
    expect(screen.getByRole("button", { name: "Make a thread with AI" })).toBeEnabled()

    await user.click(screen.getByRole("button", { name: "Undo" }))
    await waitFor(() => expect(composer()).toHaveValue("First thought. Second thought."))
    expect(screen.queryByDisplayValue("Second thought.")).not.toBeInTheDocument()
  })

  it("in thread mode a free-text edit sends every part and writes each back", async () => {
    const requests = answer({ reply: "Fixed.", new_parts: ["Part one.", "Part two, fixed."] })
    const user = setup()
    openModal(makePost({
      content: "Part one.", isThread: true, segments: [makePostSegment({ content: "part two" })],
    }))

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    fireEvent.change(screen.getByPlaceholderText("Ask the assistant…"), { target: { value: "fix grammar" } })
    await user.click(screen.getByRole("button", { name: "Send" }))

    const body = await sentBody(requests)
    expect(body).toMatchObject({ parts: ["Part one.", "part two"], instruction: "fix grammar" })
    expect(body).not.toHaveProperty("action")
    expect(await screen.findByDisplayValue("Part two, fixed.")).toBeInTheDocument()
  })

  it("a Fix sends its key and no rule text: the server adds the user's format rules", async () => {
    const requests = answer({ reply: "Fixed.", new_post_text: "A fixed post." })
    const user = setup()
    openModal(makePost({ content: "a pots" }))

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.click(screen.getByRole("button", { name: "Choose the fix" }))
    await user.click(await screen.findByText("Fix & Format"))

    const body = await sentBody(requests)
    expect(body).toMatchObject({ quick_action: "fix-format", post_text: "a pots" })
    expect(String(body.instruction)).not.toContain("Formatting:")
    await waitFor(() => expect(composer()).toHaveValue("A fixed post."))
  })

  it("Improve on a single post writes one text into the Original; the chips show their labels", async () => {
    const requests = answer({ reply: "Sharper.", new_parts: ["A sharper post."] })
    const user = setup()
    openModal(makePost({ content: "a post" }))

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    // The copilot actions are labelled chips; Fix is a split button whose main part
    // runs the chosen fix (Fix grammar until one is picked) and whose chevron lists
    // the three. A disabled Adapt says why on hover.
    for (const name of ["Make a thread with AI", "Adapt for this network"]) {
      expect(screen.getByText(name)).toBeVisible()
    }
    expect(screen.getByTestId("assistant-fix-run")).toHaveTextContent("Fix grammar")
    expect(screen.queryByText("Fix & Format")).not.toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Choose the fix" }))
    for (const name of ["Format", "Fix & Format"]) {
      expect(await screen.findByText(name)).toBeVisible()
    }
    await user.keyboard("{Escape}")
    expect(screen.getByRole("button", { name: "Adapt for this network" })).toBeDisabled()
    await user.hover(screen.getByTestId("copilot-adapt"))
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Open one channel's version to adapt it for its network")
    await user.click(screen.getByRole("button", { name: "Improve" }))

    expect(await sentBody(requests)).toMatchObject({ action: "improve", parts: ["a post"] })
    await waitFor(() => expect(composer()).toHaveValue("A sharper post."))
  })

  it("a part over X's write-for advice but under what it accepts is worded as a target", async () => {
    // An X account whose tier is unread: 280 advised, 25,000 accepted (the counter's).
    const x = makeXConnector({ platform_username: "alice" })
    const long = "word ".repeat(61).trim() + "!!" // 306 characters
    answer({ reply: "Sharper.", new_parts: ["Short one.", long], part_limit: 280, parts_over_limit: [2] })
    const user = setup()
    openModal(makePost({ content: "a post", socialConnectionId: x.id }), [x])

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    expect(screen.getByRole("button", { name: "Adapt for X" })).toBeEnabled()
    await user.click(screen.getByRole("button", { name: "Improve" }))

    expect(await screen.findByText("Part 2 is 306 characters — aim for 280 for X.")).toBeInTheDocument()
    expect(screen.queryByText(/still over/)).not.toBeInTheDocument()
  })

  it("a part past what the account accepts names the counter's limit", async () => {
    const x = makeXConnector({ platform_username: "alice", text_limits: { limit: 280, publish_limit: 280 } as ConnectorResponse["text_limits"] })
    const long = "word ".repeat(61).trim() + "!!"
    answer({ reply: "Sharper.", new_parts: [long], part_limit: 280, parts_over_limit: [1] })
    const user = setup()
    openModal(makePost({ content: "a post", socialConnectionId: x.id }), [x])

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.click(screen.getByRole("button", { name: "Improve" }))

    expect(await screen.findByText("The post is 306 characters — X takes up to 280.")).toBeInTheDocument()
  })

  it("a manual edit to any thread part after an AI change hides Undo", async () => {
    answer({ reply: "Fixed.", new_parts: ["Part one.", "Part two, fixed."] })
    const user = setup()
    openModal(makePost({
      content: "Part one.", isThread: true, segments: [makePostSegment({ content: "part two" })],
    }))

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.click(screen.getByRole("button", { name: "Improve" }))
    const second = await screen.findByDisplayValue("Part two, fixed.")
    expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument()

    fireEvent.change(second, { target: { value: "Part two, fixed. Mine." } })
    await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument())
    expect(screen.getByDisplayValue("Part two, fixed. Mine.")).toBeInTheDocument()
  })

  it("Adapt writes only the selected account's version; the Original keeps its text", async () => {
    const { x, bsky, post, rows } = twoAccounts()
    const requests = answer({ reply: "Adapted.", new_parts: ["Bluesky copy."] })
    const user = setup()
    openModal(post, [x, bsky], rows)

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    // The Original goes to two networks: Adapt waits for one account's version.
    expect(screen.getByRole("button", { name: "Adapt for this network" })).toBeDisabled()
    // On All channels the header names no scope; on a channel's tab it names whose version.
    expect(screen.queryByTestId("composer-assistant-scope")).not.toBeInTheDocument()

    await user.click(await screen.findByRole("tab", { name: /bob\.bsky\.social/ }))
    expect(screen.getByTestId("composer-assistant-scope")).toHaveTextContent("Editing @bob.bsky.social's version")
    await user.click(screen.getByRole("button", { name: "Adapt for Bluesky" }))

    expect(await sentBody(requests)).toMatchObject({
      action: "adapt", social_connection_id: bsky.id, parts: ["The original copy."],
    })
    await waitFor(() => expect(composer()).toHaveValue("Bluesky copy."))

    await user.click(screen.getByRole("tab", { name: "All channels" }))
    expect(composer()).toHaveValue("The original copy.")
  })

  it("Adapt on an account in thread mode writes that account's parts, not the Original's", async () => {
    const { x, bsky, rows } = twoAccounts()
    const post = makePost({
      content: "Original one.", socialConnectionId: x.id, isThread: true,
      segments: [makePostSegment({ content: "Original two." })],
    })
    const requests = answer({ reply: "Adapted.", new_parts: ["Bsky one.", "Bsky two.", "Bsky three."] })
    const user = setup()
    openModal(post, [x, bsky], rows.map((row) => ({ ...row, postId: post.id })))

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.click(await screen.findByRole("tab", { name: /bob\.bsky\.social/ }))
    await user.click(screen.getByRole("button", { name: "Adapt for Bluesky" }))

    expect(await sentBody(requests)).toMatchObject({
      action: "adapt", social_connection_id: bsky.id, parts: ["Original one.", "Original two."],
    })
    expect(await screen.findByDisplayValue("Bsky three.")).toBeInTheDocument()
    expect(composer()).toHaveValue("Bsky one.")

    await user.click(screen.getByRole("tab", { name: "All channels" }))
    expect(composer()).toHaveValue("Original one.")
    expect(screen.getByDisplayValue("Original two.")).toBeInTheDocument()
    expect(screen.queryByDisplayValue("Bsky three.")).not.toBeInTheDocument()
  })

  it("combining a thread into one post keeps part 2's image in the saved post", async () => {
    answer({ reply: "Combined.", new_parts: ["One combined post."] })
    const x = makeXConnector({ platform_username: "alice" })
    const image = makePostMedia({ id: "img-part-2" })
    const user = setup()
    openModal(makePost({
      content: "Part one.", socialConnectionId: x.id, isThread: true,
      segments: [makePostSegment({ content: "Part two.", media: [image] })],
    }), [x])
    const requests = captureRequests()

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.click(screen.getByRole("button", { name: "Improve" }))
    await waitFor(() => expect(composer()).toHaveValue("One combined post."))
    await user.click(screen.getByRole("button", { name: "Save draft" }))

    await waitFor(async () => expect((await requests.all()).some((r) => r.method === "PUT")).toBe(true))
    const put = (await requests.all()).find((r) => r.method === "PUT" && r.path.startsWith("/api/posts/"))!
    const body = put.jsonBody as { parts?: { content: string; media_ids: string[] }[] }
    expect(body.parts).toHaveLength(1)
    expect(body.parts?.[0].media_ids).toEqual(["img-part-2"])
  })

  it("Improve on an account kept as one-part parts writes there, so the new text shows", async () => {
    const { x, bsky, rows } = twoAccounts()
    const post = makePost({
      content: "The original copy.", socialConnectionId: x.id,
      perConnectionSettings: { [bsky.id]: makePerConnectionSettings({ partsOverride: ["Old sky copy."] }) },
    })
    answer({ reply: "Sharper.", new_parts: ["New sky copy."] })
    const user = setup()
    openModal(post, [x, bsky], rows.map((row) => ({ ...row, postId: post.id })))

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.click(await screen.findByRole("tab", { name: /bob\.bsky\.social/ }))
    await waitFor(() => expect(composer()).toHaveValue("Old sky copy."))
    await user.click(screen.getByRole("button", { name: "Improve" }))
    await waitFor(() => expect(composer()).toHaveValue("New sky copy."))

    await user.click(screen.getByRole("button", { name: "Undo" }))
    await waitFor(() => expect(composer()).toHaveValue("Old sky copy."))
  })

  it("Improve on the Original names the account that keeps its own version", async () => {
    const { x, bsky, rows } = twoAccounts()
    const post = makePost({
      content: "The original copy.", socialConnectionId: x.id,
      perConnectionSettings: { [bsky.id]: makePerConnectionSettings({ partsOverride: ["Old sky copy."] }) },
    })
    answer({ reply: "Changed: x.", new_parts: ["The sharper original."] })
    const user = setup()
    openModal(post, [x, bsky], rows.map((row) => ({ ...row, postId: post.id })))

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.click(screen.getByRole("button", { name: "Improve" }))
    await waitFor(() => expect(composer()).toHaveValue("The sharper original."))
    expect(await screen.findByText(/@bob\.bsky\.social keeps its own version, so this change isn't there/))
      .toBeInTheDocument()
    expect(screen.queryByText(/@alice keeps/)).not.toBeInTheDocument()

    // Its tab still holds its own copy: the note is why.
    await user.click(screen.getByRole("tab", { name: /bob\.bsky\.social/ }))
    await waitFor(() => expect(composer()).toHaveValue("Old sky copy."))
  })

  it("Cut in thread mode is Shorten with N as each part's cap", async () => {
    const requests = answer({ reply: "Shorter.", new_parts: ["One.", "Two."], part_limit: 280 })
    const user = setup()
    openModal(makePost({
      content: "Part one is long.", isThread: true, segments: [makePostSegment({ content: "Part two is long." })],
    }))

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.click(screen.getByRole("button", { name: "Cut to length" }))
    await user.click(await screen.findByRole("menuitem", { name: /280/ }))

    expect(await sentBody(requests)).toMatchObject({
      action: "shorten", target_char_limit: 280, parts: ["Part one is long.", "Part two is long."],
    })
    expect(await screen.findByDisplayValue("Two.")).toBeInTheDocument()
  })
})
