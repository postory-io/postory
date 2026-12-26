import { vi } from "vitest"
vi.setConfig({ testTimeout: 30_000 })
vi.mock("@/services/scheduled-posts", async (original) => ({
  ...(await original<typeof import("@/services/scheduled-posts")>()), listPostRows: vi.fn(async () => []),
}))

import { http, HttpResponse } from "msw"
import { CreatePostModal } from "./CreatePostModal"
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext"
import { makePost } from "@/test/factories/posts"
import { makeXConnector, makeThreadsConnector } from "@/test/factories/connectors"
import { makeReferenceData, makeSubscriptionReferenceData } from "@/test/factories/reference"
import { renderWith, makeReferenceValue } from "@/test/render/providers"
import { fireEvent, screen, userEvent, waitFor } from "@/test/render"
import { server } from "@/test/msw/server"
import { api } from "@/test/msw/base"
import type { AllReferences } from "@/types/reference"
import type { AssistantEditRequest } from "@/services/assistant"

const post = makePost({ content: "An original post." })
const reloadQuietly = vi.fn(async () => {})
function Modal({ refs, open = true }: { refs: AllReferences; open?: boolean }) {
  return <ReferenceDataContext.Provider value={makeReferenceValue({ data: refs, reloadQuietly })}>
    <CreatePostModal open={open} onOpenChange={vi.fn()} connectors={[]} filterConnectionId={null}
      onPostCreated={vi.fn()} initialPost={post} initialScheduledPosts={[]} />
  </ReferenceDataContext.Provider>
}
const user = userEvent.setup({ delay: null })
const source = () => screen.getByRole("combobox", { name: "Assistant source" })
async function pick(label: string) {
  await user.click(source())
  await user.click(await screen.findByRole("option", { name: label }))
}
async function send() {
  fireEvent.change(screen.getByPlaceholderText("Ask the assistant…"), { target: { value: "Improve this opening" } })
  await user.click(screen.getByRole("button", { name: "Send" }))
}
function replies(failFirst = false) {
  const sent: AssistantEditRequest[] = []
  server.use(http.post(api("/api/assistant/edit"), async ({ request }) => {
    sent.push(await request.json() as AssistantEditRequest)
    if (failFirst && sent.length === 1) return HttpResponse.json({ detail: "Unavailable", code: "local_subscription_refused", state: "unavailable" }, { status: 503 })
    return HttpResponse.json({ reply: "Updated.", new_post_text: "A clearer post." })
  }))
  return sent
}

it("keeps API initially, forwards the explicit fast source through actions and retries, and resets only on modal close", async () => {
  const sent = replies()
  const refs = makeSubscriptionReferenceData({ claude: "ready", codex: "ready" })
  const view = renderWith(<Modal refs={refs} />, { auth: true })
  await user.click(screen.getByTestId("composer-assistant-toggle"))
  expect(await screen.findByRole("combobox", { name: "Assistant source" })).toHaveTextContent("Use API")
  await pick("Use Claude subscription · Haiku")
  await send()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0].ai_source).toBe("claude_subscription")
  await user.click(await screen.findByTestId("assistant-result-retry"))
  await waitFor(() => expect(sent).toHaveLength(2))
  expect(sent[1].ai_source).toBe("claude_subscription")

  await user.click(screen.getByRole("button", { name: "Close assistant" }))
  await user.click(screen.getByTestId("composer-assistant-toggle"))
  expect(await screen.findByRole("combobox", { name: "Assistant source" })).toHaveTextContent("Use Claude subscription · Haiku")
  view.rerender(<Modal refs={makeSubscriptionReferenceData({ claude: "unavailable", codex: "logged_out" })} />)
  expect(source()).toHaveTextContent("Use Claude subscription · Haiku")
  // A picked source that is not ready says so under the control (a lazy chunk).
  expect(await screen.findByTestId("model-section-status-claude")).toBeInTheDocument()
  await user.click(source())
  expect(screen.getByRole("option", { name: "Use Claude subscription · Haiku" })).toHaveAttribute("data-disabled")
  expect(screen.getByRole("option", { name: "Use Codex subscription · Luna" })).toHaveAttribute("data-disabled")
  await user.keyboard("{Escape}")
  await send()
  await waitFor(() => expect(sent).toHaveLength(3))
  expect(sent[2].ai_source).toBe("claude_subscription")

  view.rerender(<Modal refs={refs} open={false} />)
  await waitFor(() => expect(screen.queryByTestId("composer-assistant")).not.toBeInTheDocument())
  view.rerender(<Modal refs={refs} />)
  expect(await screen.findByRole("combobox", { name: "Assistant source" })).toHaveTextContent("Use API")
})

it("retains a failed request's source even after choosing API, and offers connected Codex", async () => {
  const sent = replies(true)
  renderWith(<Modal refs={makeSubscriptionReferenceData({ claude: "ready", codex: "ready" })} />, { auth: true })
  await user.click(screen.getByTestId("composer-assistant-toggle"))
  await screen.findByRole("combobox", { name: "Assistant source" })
  await pick("Use Codex subscription · Luna")
  await send()
  await screen.findByRole("button", { name: "Retry" })
  await pick("Use API")
  await user.click(screen.getByRole("button", { name: "Retry" }))
  await waitFor(() => expect(sent).toHaveLength(2))
  expect(sent.map(request => request.ai_source)).toEqual(["codex_subscription", "codex_subscription"])
})

it("has no source control or status refresh without local sections, and sends API", async () => {
  reloadQuietly.mockClear()
  const sent = replies()
  renderWith(<Modal refs={makeReferenceData()} />, { auth: true })
  await user.click(screen.getByTestId("composer-assistant-toggle"))
  expect(screen.queryByRole("combobox", { name: "Assistant source" })).not.toBeInTheDocument()
  await send()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0].ai_source).toBe("api")
  expect(reloadQuietly).not.toHaveBeenCalled()
})

it("uses the chosen source for Adapt for each channel's separate request path", async () => {
  const sent: AssistantEditRequest[] = []
  server.use(http.post(api("/api/assistant/edit"), async ({ request }) => {
    sent.push(await request.json() as AssistantEditRequest)
    return HttpResponse.json({ reply: "Adapted.", new_post_text: null, new_parts: ["Fits the channel."] })
  }))
  const x = makeXConnector({ text_limits: { limit: 280, publish_limit: 280 } })
  const threads = makeThreadsConnector()
  renderWith(<CreatePostModal open onOpenChange={vi.fn()} connectors={[x, threads]} filterConnectionId={null}
    onPostCreated={vi.fn()} initialScheduledPosts={[]} initialPost={makePost({ content: "word ".repeat(60),
      socialConnectionId: x.id, perConnectionSettings: { [threads.id]: { target: true } } })} />,
    { auth: true, referenceData: { data: makeSubscriptionReferenceData({ claude: "ready", codex: "ready" }) } })
  await user.click(screen.getByTestId("composer-assistant-toggle"))
  await screen.findByRole("combobox", { name: "Assistant source" })
  await pick("Use Codex subscription · Luna")
  await user.click(screen.getByTestId("assistant-suggestion-adapt_each"))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ ai_source: "codex_subscription", action: "adapt", social_connection_id: x.id })
})

it("lists every switched-on chat subscription, a new provider too, by its name and source; an unready one disabled", async () => {
  const sent = replies()
  renderWith(<Modal refs={makeSubscriptionReferenceData({ claude: "ready", codex: "ready", grok: "ready", gemini: "logged_out", mistral: "ready" })} />, { auth: true })
  await user.click(screen.getByTestId("composer-assistant-toggle"))
  await user.click(await screen.findByRole("combobox", { name: "Assistant source" }))
  expect((await screen.findAllByRole("option")).map((o) => o.textContent)).toEqual([
    "Use API", "Use Claude subscription · Haiku", "Use Codex subscription · Luna",
    "Use Grok subscription · Grok 4.7 Build Fast", "Use Gemini subscription · Helium Low",
    "Use Mistral subscription",  // a provider with no fast model named here: by its name alone
  ])
  expect(screen.getByRole("option", { name: "Use Gemini subscription · Helium Low" })).toHaveAttribute("data-disabled")
  await user.click(screen.getByRole("option", { name: "Use Grok subscription · Grok 4.7 Build Fast" }))
  expect(source()).toHaveTextContent("Use Grok subscription · Grok 4.7 Build Fast")
  await send()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0].ai_source).toBe("grok_subscription")
})
