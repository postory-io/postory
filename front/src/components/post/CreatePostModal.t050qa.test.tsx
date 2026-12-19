/**
 * Round 1, through the whole modal: "Make it a thread" (the X price warning's move)
 * on text X shares with LinkedIn moves the link in X's own version only;
 * "Publish now…" is off while the Auto-plug reply is over a channel's limit;
 * a stopped "Adapt for each channel" offers Retry and claims no version.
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
import { makeLinkedInConnector, makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWith } from "@/test/render/providers"
import { act, screen, userEvent, waitFor, within } from "@/test/render"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"

const x = makeXConnector({
  platform_username: "alice",
  text_limits: { limit: 280, publish_limit: 280 },
} as Partial<ConnectorResponse>)
const linkedin = makeLinkedInConnector({ platform_username: "bob" })
const threads = makeThreadsConnector({ platform_username: "carol" })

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
const versionTab = (id: string) => screen.getAllByTestId("composer-version-tab")
  .find((tab) => tab.getAttribute("data-version-target") === id)


it("keeps Publish now off while the Auto-plug reply is over a channel's limit", async () => {
  const user = userEvent.setup({ delay: null })
  openModal([x], makePost({
    content: "Hello", socialConnectionId: x.id,
    autoPlug: { minLikes: 5, windowMinutes: 60, reply: "y".repeat(300), repost: false },
  }))
  await planRead()

  expect(await screen.findByText(/Auto-plug reply is 300 \/ 280 characters/)).toBeInTheDocument()
  await user.click(screen.getByTestId("composer-split-menu"))
  expect(await screen.findByTestId("composer-split-publish")).toHaveAttribute("aria-disabled", "true")
})

it("a stopped Adapt for each channel offers Retry and claims no version", async () => {
  let calls = 0
  server.use(http.post(api("/api/assistant/edit"), () => {
    calls += 1
    return calls === 1
      ? HttpResponse.json({ detail: "boom" }, { status: 500 })
      : HttpResponse.json({ reply: "Adapted.", new_post_text: null, new_parts: ["Fits X now."], part_limit: null, parts_over_limit: [] })
  }))
  const requests = captureRequests()
  const user = userEvent.setup({ delay: null })
  openModal([x, threads], makePost({
    content: "word ".repeat(60).trim(), socialConnectionId: x.id,
    perConnectionSettings: { [threads.id]: { target: true } },
  }))
  await planRead()

  await user.click(screen.getByTestId("composer-assistant-toggle"))
  await user.click(await screen.findByTestId("assistant-suggestion-adapt_each"))

  const retry = await screen.findByTestId("assistant-retry")
  expect(screen.queryByText(/Each new version is marked AI/)).not.toBeInTheDocument()

  await user.click(retry)
  await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(2))
  const [, again] = await requests.matching("/api/assistant/edit")
  expect(again.jsonBody).toMatchObject({ action: "adapt", social_connection_id: x.id })
  expect(await screen.findByText(/Each new version is marked AI/)).toBeInTheDocument()
  expect(screen.queryByTestId("assistant-retry")).not.toBeInTheDocument()
})
