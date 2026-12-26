import { vi } from "vitest"
vi.setConfig({ testTimeout: 30_000 })
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/components/PublishTaskProvider", () => ({
  usePublishTask: () => ({ dispatchPublish: vi.fn(async () => true), dispatchBatch: vi.fn(async () => true), activeCount: 0, activeConnectionIdsByPost: {} }),
  PUBLISH_BATCH_FINISHED_EVENT: "postory:publish-batch-finished",
}))
import { CreatePostModal } from "./CreatePostModal"
import { makeXConnector, makeThreadsConnector, makeLinkedInConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { renderWith } from "@/test/render/providers"
import { act, fireEvent, screen, waitFor, within, userEvent } from "@/test/render"
import { captureRequests } from "@/test/msw/record"
import type { Post } from "@/types/post"

// The warning opens by itself on a 600 ms interval. Intervals still run; `pastWarning` only jumps over that wait.
beforeEach(() => { vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"], shouldAdvanceTime: true }) })
afterEach(() => { vi.useRealTimers() })
const pastWarning = () => act(async () => { await vi.advanceTimersByTimeAsync(750) })

const x = makeXConnector({ id: "x-price", platform_username: "xprice" })
const threads = makeThreadsConnector({ id: "threads-price", platform_username: "tprice" })
const channel = (name: string) => screen.getByRole("button", { name: new RegExp(`^@${name} · `) })
const text = () => screen.getByPlaceholderText("Write your post...")
function open(initialPost?: Post, initialStep?: "move_link", connectors = [x, threads]) {
  return renderWith(<CreatePostModal open onOpenChange={vi.fn()} connectors={connectors} filterConnectionId={null} onPostCreated={vi.fn()} initialPost={initialPost} initialStep={initialStep} />,
    { auth: true, referenceData: true })
}





it("the card's optional move action still works without a blocking validation issue, including an X-only override", async () => {
  open(makePost({ content: "Shared copy stays unchanged", socialConnectionId: x.id, socialConnectionPlatform: "x",
    perConnectionSettings: { [x.id]: { contentOverride: "Mail a@example.pl; link example.pl" } },
  }), "move_link")
  expect(await screen.findByDisplayValue("Mail a@example.pl; link")).toBeInTheDocument()
  expect(await screen.findByDisplayValue("example.pl")).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
})

it("a URL in the saved first comment does not warn for an ordinary root", async () => {
  open(makePost({ content: "Root without a URL", firstComment: "example.ru", socialConnectionId: x.id, socialConnectionPlatform: "x" }))
  await waitFor(() => expect(text()).toHaveValue("Root without a URL"))
  await pastWarning()
  expect(screen.queryByRole("alertdialog")).toBeNull()
})


it("the card move-link entry removes a shared root URL for both selected X accounts", async () => {
  const user = userEvent.setup({ delay: null })
  const secondX = makeXConnector({ id: "second-x-price", platform_username: "secondxprice" })
  const requests = captureRequests()
  open(makePost({ content: "Mail a@example.pl; link example.pl", socialConnectionId: x.id, socialConnectionPlatform: "x",
    perConnectionSettings: { [secondX.id]: { target: true } },
  }), "move_link", [x, secondX])
  expect(await screen.findByDisplayValue("Mail a@example.pl; link")).toBeInTheDocument()
  await pastWarning()
  expect(screen.queryByRole("alertdialog")).toBeNull()
  await user.click(screen.getByRole("button", { name: "Save draft" }))
  await waitFor(async () => {
    const writes = (await requests.all()).filter((r) => r.method === "PUT" && /\/api\/posts\//.test(r.path))
    expect(writes).toHaveLength(1)
    expect(writes[0].jsonBody).toMatchObject({ content: "Mail a@example.pl; link", parts: [{ content: "Mail a@example.pl; link" }, { content: "example.pl" }] })
  })
})


it.each([
  { entry: "card", label: "parts override", own: { partsOverride: ["X reference x-only.ru"] } },
])("$entry move keeps shared LinkedIn URL and moves only X's $label", async ({ entry, own }) => {
  const user = userEvent.setup({ delay: null })
  const linkedIn = makeLinkedInConnector({ id: "li-price", platform_username: "liprice" })
  const requests = captureRequests()
  open(makePost({ content: "LinkedIn reference li-only.pl", socialConnectionId: x.id, socialConnectionPlatform: "x",
    perConnectionSettings: { [x.id]: own, [linkedIn.id]: { target: true } },
  }), entry === "card" ? "move_link" : undefined, [x, linkedIn])
  if (entry === "warning") {
    const warning = await screen.findByRole("alertdialog")
    await waitFor(() => expect(getComputedStyle(within(warning).getByRole("button", { name: "Make it a thread" })).pointerEvents).not.toBe("none"))
    await user.click(within(warning).getByRole("button", { name: "Make it a thread" }))
  }
  expect(await screen.findByDisplayValue("X reference")).toBeInTheDocument()
  expect(await screen.findByDisplayValue("x-only.ru")).toBeInTheDocument()
  await pastWarning()
  expect(screen.queryByRole("alertdialog")).toBeNull()
  await user.click(screen.getByRole("button", { name: "Save draft" }))
  await waitFor(async () => {
    const writes = (await requests.all()).filter((r) => r.method === "PUT" && /\/api\/posts\//.test(r.path))
    expect(writes).toHaveLength(1)
    expect(writes[0].jsonBody).toMatchObject({ content: "LinkedIn reference li-only.pl",
      parts: [{ content: "LinkedIn reference li-only.pl" }],
      connection_parts_overrides: { [x.id]: [{ content: "X reference" }, { content: "x-only.ru" }] },
    })
  })
})
