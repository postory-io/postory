/**
 * Stage 5 — the assistant in its column, judged on the wire and in the
 * editor: a red counter's one-click "Shorten for X with AI", the Keep · Undo ·
 * Try again bar over the edit, the starters of an empty post, and "Adapt for
 * each channel" writing an AI-marked version for the channel the copy misfits.
 */
import { vi } from "vitest"

vi.setConfig({ testTimeout: 30_000 })
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

import { http, HttpResponse } from "msw"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { onOpenPostInChat, type OpenInChatRequest } from "@/lib/openPostInChat"
import { makeBlueskyConnector, makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { backendPost, type WirePost } from "@/test/factories/backend"
import { makePost } from "@/test/factories/posts"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWith } from "@/test/render/providers"
import { act, fireEvent, screen, userEvent, waitFor, within } from "@/test/render"
import type { AssistantEditRequest } from "@/services/assistant"
import type { MediaAsset } from "@/services/mediaLibrary"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"

const LONG = "word ".repeat(60).trim()
const x = makeXConnector({
  platform_username: "alice",
  text_limits: { limit: 280, publish_limit: 280 },
} as Partial<ConnectorResponse>)
const threads = makeThreadsConnector({ platform_username: "bob" })

function openModal(connectors: ConnectorResponse[], initialPost: Post) {
  return renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={connectors} filterConnectionId={null}
      onPostCreated={vi.fn()} initialPost={initialPost} initialScheduledPosts={[]}
    />,
    { auth: true, referenceData: true },
  )
}

/** The assistant answers each call with the next of `answers`. */
function answering(...answers: Record<string, unknown>[]) {
  let call = 0
  server.use(http.post(api("/api/assistant/edit"), () => {
    const answer = answers[Math.min(call, answers.length - 1)]
    call += 1
    return HttpResponse.json({ new_post_text: null, new_parts: null, part_limit: null, parts_over_limit: [], ...answer })
  }))
  return captureRequests()
}

const singleEditor = () => document.querySelector<HTMLTextAreaElement>('[data-composer-editor="single"]')!
const planRead = () => act(async () => {})

describe("Shorten for X with AI, and the edit's Keep · Undo · Try again", () => {
  it("a red X counter shortens in one click; the bar keeps, undoes and tries again", async () => {
    const requests = answering(
      { reply: "Cut.", new_post_text: "Short version." },
      { reply: "Cut.", new_post_text: "Another short one." },
    )
    const user = userEvent.setup({ delay: null })
    openModal([x], makePost({ content: LONG, socialConnectionId: x.id }))
    await planRead()

    await user.click(await screen.findByTestId("network-counter-shorten"))

    // The assistant opens and Cut to X's 280 runs, saying where the post goes.
    expect(await screen.findByTestId("composer-assistant")).toBeInTheDocument()
    await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(1))
    const [first] = await requests.matching("/api/assistant/edit")
    const body = first.jsonBody as AssistantEditRequest
    expect(body.target_char_limit).toBe(280)
    expect(body.post_text).toBe(LONG)
    expect(body.channels).toEqual([{ label: "X", char_limit: 280 }])
    // The format rules are the server's to add (post_format), never sent as text.
    expect(body.format_rules).toBe(true)
    expect(body.instruction).not.toContain("Formatting:")
    await waitFor(() => expect(singleEditor()).toHaveValue("Short version."))

    // Try again asks once more from the text it started from, for another version.
    const bar = await screen.findByTestId("assistant-result-bar")
    await user.click(within(bar).getByTestId("assistant-result-retry"))
    await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(2))
    const second = (await requests.matching("/api/assistant/edit"))[1].jsonBody as AssistantEditRequest
    expect(second.post_text).toBe(LONG)
    expect(second.instruction).toContain("Try again: write a different version from this one:")
    expect(second.instruction).toContain("Short version.")
    expect(second.format_rules).toBe(true)
    await waitFor(() => expect(singleEditor()).toHaveValue("Another short one."))

    // Undo puts back the text before the edit; the bar goes with it.
    await user.click(screen.getByTestId("assistant-result-undo"))
    await waitFor(() => expect(singleEditor()).toHaveValue(LONG))
    expect(screen.queryByTestId("assistant-result-bar")).not.toBeInTheDocument()
  })

  it("with several channels it shortens X's own version, the shared text left for the rest", async () => {
    const requests = answering({ reply: "Cut.", new_post_text: "Short for X." })
    const user = userEvent.setup({ delay: null })
    openModal([x, threads], makePost({
      content: LONG, socialConnectionId: x.id, perConnectionSettings: { [threads.id]: { target: true } },
    }))
    await planRead()

    const shorten = await screen.findAllByTestId("network-counter-shorten")
    expect(shorten.map((item) => item.getAttribute("data-platform"))).toEqual(["x"])
    await user.click(shorten[0])

    await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(1))
    const [request] = await requests.matching("/api/assistant/edit")
    expect(request.jsonBody).toMatchObject({ social_connection_id: x.id, target_char_limit: 280, post_text: LONG })
    await waitFor(() => expect(singleEditor()).toHaveValue("Short for X."))
    const xTab = screen.getAllByTestId("composer-version-tab")
      .find((tab) => tab.getAttribute("data-version-target") === x.id)!
    expect(xTab).toHaveAttribute("aria-selected", "true")
    await user.click(screen.getByTestId("composer-version-tab-all"))
    expect(singleEditor()).toHaveValue(LONG)
  })

  it("Keep closes the bar and leaves the edit", async () => {
    answering({ reply: "Cut.", new_post_text: "Short version." })
    const user = userEvent.setup({ delay: null })
    openModal([x], makePost({ content: LONG, socialConnectionId: x.id }))
    await planRead()

    await user.click(await screen.findByTestId("network-counter-shorten"))
    await user.click(await screen.findByTestId("assistant-result-keep"))

    expect(screen.queryByTestId("assistant-result-bar")).not.toBeInTheDocument()
    expect(singleEditor()).toHaveValue("Short version.")
  })
})

describe("the assistant's suggestions", () => {
  it("an empty post offers starters that fill the input, and a thread starter asks for parts", async () => {
    const requests = answering({ reply: "Done.", new_parts: ["Part one is here.", "Part two is here."] })
    const user = userEvent.setup({ delay: null })
    openModal([x], makePost({ content: "", socialConnectionId: x.id }))
    await planRead()

    await user.click(screen.getByTestId("composer-assistant-toggle"))
    const chips = await screen.findByTestId("assistant-suggestions")
    expect(within(chips).getByText("Write a post about…")).toBeInTheDocument()
    expect(within(chips).getByText("Post from a link")).toBeInTheDocument()

    await user.click(within(chips).getByTestId("assistant-suggestion-thread_about"))
    const input = screen.getByPlaceholderText("Ask the assistant…")
    expect(input).toHaveValue("Write a thread about ")
    expect(input).toHaveFocus()
    await user.type(input, "shipping fast")
    await user.click(screen.getByRole("button", { name: "Send" }))

    await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(1))
    const [request] = await requests.matching("/api/assistant/edit")
    expect(request.jsonBody).toMatchObject({ instruction: "Write a thread about shipping fast", parts: [""] })
    expect(await screen.findAllByTestId("thread-part")).toHaveLength(2)
  })

  it("Adapt for each channel writes an AI version for the channel the copy does not fit", async () => {
    const requests = answering({ reply: "Adapted.", new_parts: ["Fits X now."] })
    const user = userEvent.setup({ delay: null })
    openModal([x, threads], makePost({
      content: LONG, socialConnectionId: x.id, perConnectionSettings: { [threads.id]: { target: true } },
    }))
    await planRead()

    await user.click(screen.getByTestId("composer-assistant-toggle"))
    await user.click(await screen.findByTestId("assistant-suggestion-adapt_each"))

    await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(1))
    const [request] = await requests.matching("/api/assistant/edit")
    // Only X misfits (280); Threads (500) keeps the shared text.
    expect(request.jsonBody).toMatchObject({ action: "adapt", social_connection_id: x.id, parts: [LONG] })
    const tabs = await screen.findAllByTestId("composer-version-tab")
    const xTab = tabs.find((tab) => tab.getAttribute("data-version-target") === x.id)!
    const threadsTab = tabs.find((tab) => tab.getAttribute("data-version-target") === threads.id)!
    await waitFor(() => expect(within(xTab).getByTestId("composer-version-ai")).toBeInTheDocument())
    expect(within(threadsTab).queryByTestId("composer-version-ai")).not.toBeInTheDocument()
  })

  it("the shared text is written for the channels that take it, not for one with its own version", async () => {
    const own = { target: true, contentOverride: "X's own words." }
    const cases = [
      // X keeps its own version: Threads alone takes the shared text.
      { settings: { [x.id]: own, [threads.id]: { target: true } }, connection: threads.id, limits: [500] },
      // Both do: it goes nowhere yet, so no channel and no limit.
      { settings: { [x.id]: own, [threads.id]: { target: true, contentOverride: "Threads' own." } }, connection: null, limits: undefined },
    ]
    for (const { settings, connection, limits } of cases) {
      const requests = answering({ reply: "Better.", new_parts: ["Better words."] })
      const user = userEvent.setup({ delay: null })
      const { unmount } = openModal([x, threads], makePost({ content: "Shared words.", socialConnectionId: x.id, perConnectionSettings: settings }))
      await planRead()
      await user.click(screen.getByRole("button", { name: "AI assistant" }))
      await user.click(screen.getByRole("button", { name: "Improve" }))
      await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(1))
      const [request] = await requests.matching("/api/assistant/edit")
      const body = request.jsonBody as { social_connection_id: string | null; channels?: { char_limit: number }[]; target_char_limit?: number }
      expect(body.social_connection_id).toBe(connection)
      expect(body.channels?.map((channel) => channel.char_limit)).toEqual(limits)
      expect(body.target_char_limit).toBeUndefined()
      unmount()
    }
  })

  it("once every channel has its own version, the shared text answers to no network's limit", async () => {
    // After Adapt gave Bluesky its own copy, Bluesky's 300 stayed red on All channels.
    const bluesky = makeBlueskyConnector({ platform_username: "carol.bsky.social" })
    const requests = answering({ reply: "Adapted.", new_parts: ["Fits now."] })
    const user = userEvent.setup({ delay: null })
    openModal([x, bluesky], makePost({
      content: "word ".repeat(70).trim(), socialConnectionId: x.id, perConnectionSettings: { [bluesky.id]: { target: true } },
    }))
    await planRead()
    expect(await screen.findByText(/posts can be up to/)).toBeInTheDocument()

    await user.click(screen.getByTestId("composer-assistant-toggle"))
    await user.click(await screen.findByTestId("assistant-suggestion-adapt_each"))

    await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(2))
    await waitFor(() => expect(screen.queryByText(/posts can be up to/)).not.toBeInTheDocument())
    expect(singleEditor()).not.toHaveAttribute("aria-invalid", "true")
  })
})


describe("an ask only the chat can do", () => {
  function ask(column: HTMLElement, text: string) {
    const input = within(column).getByPlaceholderText("Ask the assistant…")
    fireEvent.change(input, { target: { value: text } })
    fireEvent.keyDown(input, { key: "Enter" })
  }

  it("offers Continue in chat, which takes the post and the ask along", async () => {
    answering({ reply: "I can't draw images here.", needs_chat: true })
    const asked = vi.fn<(request: OpenInChatRequest) => void>()
    const off = onOpenPostInChat(asked)
    const user = userEvent.setup({ delay: null })
    const post = makePost({ content: "Hello", socialConnectionId: x.id })
    openModal([x], post)
    await planRead()
    await user.click(screen.getByRole("button", { name: /AI assistant/ }))
    const column = await screen.findByTestId("composer-assistant")
    ask(column, "draw me a cat")
    await user.click(await within(column).findByTestId("assistant-continue-in-chat"))
    await waitFor(() => expect(asked).toHaveBeenCalledWith(expect.objectContaining({
      postId: post.id, source: "assistant", ask: "draw me a cat",
    })))
    expect(singleEditor()?.value ?? "").not.toContain("cat")
    off()
  })

  /** A new post's window; `asked` is what Continue in chat hands over. */
  function openNew(assets?: MediaAsset[]) {
    const asked = vi.fn<(request: OpenInChatRequest) => void>()
    const off = onOpenPostInChat(asked)
    renderWith(
      <CreatePostModal open onOpenChange={vi.fn()} connectors={[threads]} filterConnectionId={threads.id} onPostCreated={vi.fn()} initialLibraryAssets={assets} />,
      { auth: true, referenceData: true },
    )
    return { asked, off, user: userEvent.setup({ delay: null }) }
  }
  async function askForChat(user: ReturnType<typeof userEvent.setup>, text: string) {
    await user.click(screen.getByTestId("composer-assistant-toggle"))
    const column = await screen.findByTestId("composer-assistant")
    ask(column, text)
    await user.click(await within(column).findByTestId("assistant-continue-in-chat"))
  }

  it("a new post of a video alone goes along too, on a network that needs words", async () => {
    // It was taken for an empty post and deleted, and the ask went to the chat with no video.
    const video = {
      id: "v1", url: "https://cdn.test/v1.mp4", media_type: "video", mime_type: "video/mp4", file_size: 2048,
      file_name: "v1.mp4", alt_text: null, created_at: "2026-12-14T10:00:00Z", last_used_at: null, used_in_posts: 0,
    } as MediaAsset
    server.use(
      http.post(api("/api/posts"), async ({ request }) => HttpResponse.json(
        backendPost({ ...(await request.json() as Record<string, unknown>), id: "draft-1" } as Partial<WirePost>), { status: 201 })),
      http.post(api("/api/posts/draft-1/media/from-library"), () => HttpResponse.json({
        id: "m-v1", public_url: video.url, media_type: "video", mime_type: "video/mp4", file_size: 2048, file_name: "v1.mp4",
        status: "uploaded", position: 0, asset_id: "v1", uploaded_at: "2026-12-14T10:00:00Z", expires_at: null,
      })),
    )
    const requests = answering({ reply: "The chat can watch it.", needs_chat: true })
    const { asked, off, user } = openNew([video])
    await waitFor(() => expect(screen.getAllByTestId("media-item").length).toBeGreaterThan(0))
    await askForChat(user, "write a caption for this video")

    await waitFor(() => expect(asked).toHaveBeenCalledWith(expect.objectContaining({
      postId: "draft-1", ask: "write a caption for this video",
    })))
    expect((await requests.all()).filter((request) => request.method === "DELETE")).toEqual([])
    off()
  })

  it("an empty new post still goes without one", async () => {
    answering({ reply: "The chat can do that.", needs_chat: true })
    const { asked, off, user } = openNew()
    await planRead()
    await askForChat(user, "draw me a cat")
    await waitFor(() => expect(asked).toHaveBeenCalledWith(expect.objectContaining({ postId: null, ask: "draw me a cat" })))
    off()
  })
})
