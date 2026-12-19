import { IntlProvider } from "react-intl"
import { describe, expect, it, vi } from "vitest"
import enMessages from "@/locales/en.json"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { makePost } from "@/test/factories/posts"
import { assistantHandlers } from "@/test/msw/handlers/posts"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWith } from "@/test/render/providers"
import { screen, userEvent, waitFor } from "@/test/render"
import type { AssistantEditRequest } from "@/services/assistant"

vi.setConfig({ testTimeout: 30_000 })

describe("composer assistant edit audit source", () => {
  it.each([
    { source: "Studio modal", sessionId: "studio-session-1", caller: "studio_modal", refId: undefined,
      expectedCaller: "studio_modal", expectedRef: "studio-session-1" },
    { source: "Implicit Studio modal", sessionId: "studio-session-1", caller: undefined, refId: undefined,
      expectedCaller: "studio_modal", expectedRef: "studio-session-1" },
    { source: "Studio Plan tab", sessionId: undefined, caller: "studio_modal", refId: "studio-session-1",
      expectedCaller: "studio_modal", expectedRef: "studio-session-1" },
    { source: "Default modal", sessionId: undefined, caller: undefined, refId: undefined,
      expectedCaller: "drafts_modal", expectedRef: undefined },
    { source: "Drafts modal", sessionId: undefined, caller: "drafts_modal", refId: undefined,
      expectedCaller: "drafts_modal", expectedRef: undefined },
    { source: "Calendar modal", sessionId: undefined, caller: "calendar", refId: undefined,
      expectedCaller: "calendar", expectedRef: undefined },
    { source: "Home modal", sessionId: undefined, caller: "home", refId: undefined,
      expectedCaller: "home", expectedRef: undefined },
  ] as const)("sends $source caller and verified ref", async ({ sessionId, caller, refId, expectedCaller, expectedRef }) => {
    server.use(...assistantHandlers())
    const requests = captureRequests()
    const user = userEvent.setup({ delay: null })
    renderWith(
      <CreatePostModal
        open onOpenChange={vi.fn()} connectors={[]} filterConnectionId={null}
        onPostCreated={vi.fn()} initialPost={makePost()}
        sessionId={sessionId} assistantCaller={caller as AssistantEditRequest["caller"]}
        assistantRefId={refId}
      />,
      { auth: true, referenceData: true },
    )

    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.type(screen.getByPlaceholderText("Ask the assistant…"), "Make the hook clearer")
    await user.click(screen.getByRole("button", { name: "Send" }))

    await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(1))
    const [request] = await requests.matching("/api/assistant/edit")
    expect(request.jsonBody).toMatchObject({ caller: expectedCaller, instruction: "Make the hook clearer" })
    expect((request.jsonBody as Record<string, unknown>).ref_id ?? undefined).toBe(expectedRef)
  })
})

// The chat reply follows the UI language; en sends nothing, as before.
describe("composer assistant reply language", () => {
  // The words stay English: only the interface language (and so the reply language) changes.
  const deLocale = ({ children }: { children: React.ReactNode }) => (
    <IntlProvider locale="de" messages={enMessages as Record<string, string>}>{children}</IntlProvider>
  )
  const renderModal = (de: boolean) => {
    server.use(...assistantHandlers())
    const requests = captureRequests()
    renderWith(
      <CreatePostModal
        open onOpenChange={vi.fn()} connectors={[]} filterConnectionId={null}
        onPostCreated={vi.fn()} initialPost={makePost()}
      />,
      { auth: true, referenceData: true, wrappers: de ? [deLocale] : [] },
    )
    return requests
  }

  it("a non-English interface asks for a reply in its language", async () => {
    const requests = renderModal(true)
    const user = userEvent.setup({ delay: null })
    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.type(screen.getByPlaceholderText("Ask the assistant…"), "Make the hook clearer")
    await user.click(screen.getByRole("button", { name: "Send" }))

    await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(1))
    const [request] = await requests.matching("/api/assistant/edit")
    // Typed: the server answers it in its own language, not the UI's.
    expect(request.jsonBody).toMatchObject({ reply_language: "German", instruction_typed: true })
  })

  it("en sends no reply_language", async () => {
    const requests = renderModal(false)
    const user = userEvent.setup({ delay: null })
    await user.click(screen.getByRole("button", { name: "AI assistant" }))
    await user.type(screen.getByPlaceholderText("Ask the assistant…"), "Make the hook clearer")
    await user.click(screen.getByRole("button", { name: "Send" }))

    await waitFor(async () => expect(await requests.count("/api/assistant/edit")).toBe(1))
    const [request] = await requests.matching("/api/assistant/edit")
    expect(request.jsonBody as Record<string, unknown>).not.toHaveProperty("reply_language")
  })
})
