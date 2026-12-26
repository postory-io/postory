/**
 * The assistant's part picker: with several parts (a thread, comments) it works on
 * all of them or on one — the request names the part, its turn says which, and a
 * split post leaves its comment last with the comment's own wait and files.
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
import { partsFromTexts } from "@/components/post/composerAssistantParts"
import { makeXConnector } from "@/test/factories/connectors"
import { makePost, makePostSegment } from "@/test/factories/posts"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWith } from "@/test/render/providers"
import { act, fireEvent, screen, userEvent, waitFor, within } from "@/test/render"
import type { AssistantEditRequest } from "@/services/assistant"

const x = makeXConnector({ id: "x-1", platform_username: "alice" })

function answering(...answers: Record<string, unknown>[]) {
  let call = 0
  server.use(http.post(api("/api/assistant/edit"), () => HttpResponse.json({
    new_post_text: null, new_parts: null, part_sources: [], part_limit: null, parts_over_limit: [],
    ...answers[Math.min(call++, answers.length - 1)],
  })))
  return captureRequests()
}

async function openThread(...texts: string[]) {
  const user = userEvent.setup({ delay: null })
  renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()} initialScheduledPosts={[]}
      initialPost={makePost({
        id: "post-1", content: texts[0], socialConnectionId: x.id, isThread: texts.length > 1,
        segments: texts.slice(1).map((content) => makePostSegment({ content })),
      })}
    />,
    { auth: true, referenceData: true },
  )
  await act(async () => {})
  await user.click(screen.getByTestId("composer-assistant-toggle"))
  return user
}

const partFields = () => screen.getAllByTestId("thread-part").map((part) => within(part).getByRole("textbox"))
const picker = () => within(screen.getByTestId("assistant-part-picker"))
const sent = async (requests: ReturnType<typeof captureRequests>) =>
  (await requests.matching("/api/assistant/edit")).map((request) => request.jsonBody as AssistantEditRequest)

it("a post of one part has no picker", async () => {
  await openThread("The post")
  expect(screen.queryByTestId("assistant-part-picker")).not.toBeInTheDocument()
})

it("a picked comment is the one part sent to edit, outlined; Try again asks for it once more", async () => {
  const requests = answering(
    { reply: "Fixed.", new_parts: ["The post", "The comment."], part_sources: [1, 2] },
    { reply: "Fixed.", new_parts: ["The post", "A comment."], part_sources: [1, 2] },
  )
  const user = await openThread("The post", "teh comment")
  expect(picker().getByRole("button", { name: "All parts" })).toHaveAttribute("aria-pressed", "true")

  await user.click(picker().getByRole("button", { name: "Part 2" }))
  expect(within(screen.getAllByTestId("thread-part")[1]).getByRole("textbox").closest("[data-part-card]")).toHaveAttribute("data-picked")
  await user.click(screen.getByTestId("assistant-fix-run"))

  await waitFor(() => expect(partFields()[1]).toHaveValue("The comment."))
  expect((await sent(requests))[0]).toMatchObject({ edit_part: 2, parts: ["The post", "teh comment"] })
  expect(screen.getByText("Fix grammar · Part 2")).toBeInTheDocument()

  await user.click(picker().getByRole("button", { name: "All parts" }))
  await user.click(screen.getByTestId("assistant-result-retry"))
  await waitFor(() => expect(partFields()[1]).toHaveValue("A comment."))
  const again = (await sent(requests))[1]
  expect(again).toMatchObject({ edit_part: 2, parts: ["The post", "teh comment"] })
  expect(again.instruction).toContain("The comment.")

  await user.click(screen.getByTestId("assistant-result-undo"))
  await waitFor(() => expect(partFields()[1]).toHaveValue("teh comment"))
})

it("All parts names no part; an empty picked comment shuts the one-tap actions, not the input", async () => {
  const requests = answering({ reply: "Fixed.", new_parts: ["The post!", "Note"], part_sources: [1, 2] })
  const user = await openThread("The post", "Note")
  await user.click(screen.getByTestId("assistant-fix-run"))
  await waitFor(() => expect(partFields()[0]).toHaveValue("The post!"))
  expect((await sent(requests))[0]).not.toHaveProperty("edit_part")

  fireEvent.change(partFields()[1], { target: { value: "" } })
  await user.click(picker().getByRole("button", { name: "Part 2" }))
  expect(screen.getByTestId("assistant-fix-run")).toBeDisabled()
  fireEvent.change(screen.getByPlaceholderText("Ask the assistant…"), { target: { value: "Write a comment" } })
  expect(screen.getByRole("button", { name: "Send" })).toBeEnabled()
})

it("Make a thread splits the post and leaves the comment last; a removed part picks all again", async () => {
  const requests = answering({ reply: "Split.", new_parts: ["One.", "Two.", "Comment"], part_sources: [1, null, 2] })
  const user = await openThread("One. Two.", "Comment")

  await user.click(screen.getByRole("button", { name: "Make a thread with AI" }))
  await waitFor(() => expect(partFields().map((field) => (field as HTMLTextAreaElement).value)).toEqual(["One.", "Two.", "Comment"]))
  expect((await sent(requests))[0]).toMatchObject({ action: "thread", edit_part: 1 })

  await user.click(picker().getByRole("button", { name: "Part 3" }))
  await user.click(screen.getByTestId("assistant-result-undo"))
  await waitFor(() => expect(partFields()).toHaveLength(2))
  expect(picker().getByRole("button", { name: "All parts" })).toHaveAttribute("aria-pressed", "true")
})

// Typed meanwhile, the words were lost for good: the answer replaces every part, Undo brings back the parts as sent.
it("the parts are shut while the assistant works, and open again after its answer, an error and Stop", async () => {
  let settle: (response: Response) => void = () => {}
  server.use(http.post(api("/api/assistant/edit"), () => new Promise<Response>((resolve) => { settle = resolve })))
  const user = await openThread("The post", "Part two", "Part three")
  const controls = () => {
    const second = within(screen.getAllByTestId("thread-part")[1])
    return [
      ...partFields(),
      second.getByRole("button", { name: "Move part 2 up" }),
      second.getByRole("button", { name: "Remove part 2" }),
    ]
  }
  const run = async () => {
    await user.click(screen.getByTestId("assistant-fix-run"))
    for (const control of controls()) expect(control).toBeDisabled()
  }
  const open = () => waitFor(() => { for (const control of controls()) expect(control).toBeEnabled() })
  await open()

  await run()
  await act(async () => settle(HttpResponse.json({
    reply: "Fixed.", new_post_text: null, new_parts: ["One", "Two", "Three"], part_sources: [1, 2, 3], part_limit: null, parts_over_limit: [],
  })))
  await waitFor(() => expect(partFields()[1]).toHaveValue("Two"))
  await open()

  await run()
  await act(async () => settle(HttpResponse.json({ detail: "down" }, { status: 500 })))
  await open()

  await run()
  await user.click(screen.getByTestId("assistant-stop"))
  await open()
  expect(partFields()[1]).toHaveValue("Two")
})

describe("partsFromTexts", () => {
  const before = [
    { id: "a", content: "One. Two.", mediaIds: ["video"] },
    { id: "b", content: "Comment", mediaIds: ["pic"], delaySeconds: 1800 },
  ]

  it("a split keeps the comment's wait, files and id on the comment", () => {
    expect(partsFromTexts(["One.", "Two.", "Comment"], before, [1, null, 2])).toEqual([
      { id: "a", content: "One.", mediaIds: ["video"] },
      { content: "Two.", mediaIds: [] },
      { id: "b", content: "Comment", mediaIds: ["pic"], delaySeconds: 1800 },
    ])
  })

  it("a dropped part's files move to the last one; with no sources parts match by place", () => {
    expect(partsFromTexts(["Comment"], before, [2])).toEqual([{ id: "b", content: "Comment", mediaIds: ["pic", "video"] }])
    expect(partsFromTexts(["A", "B"], before).map((part) => part.id)).toEqual(["a", "b"])
  })
})
