import { http, HttpResponse } from "msw"
import { describe, expect, it, vi } from "vitest"
import { act, renderWithProviders, screen, userEvent, waitFor } from "@/test/render"
import { api } from "@/test/msw/base"
import { server } from "@/test/msw/server"
import { useChatShareChanges } from "@/hooks/useChatShare"
import type { useChatShare } from "@/hooks/useChatShare"
import { ShareChatButton } from "./ShareChatButton"

// The dialog has its own tests; here it hands out the state the header holds.
const held = vi.hoisted(() => ({ share: null as unknown }))
vi.mock("@/components/share/ShareChatDialog", () => ({
  ShareChatDialog: ({ share }: { share: unknown }) => { held.share = share; return null },
}))
const share = () => held.share as ReturnType<typeof useChatShare>

const PATH = api("/api/sessions/chat-1/share-link")
const LINK = { url: "https://postory.io/share/tok", created_at: "2026-12-12T10:00:00Z" }

describe("ShareChatButton", () => {
  it("says Share on a private chat, Public once it is made public, and tells the page", async () => {
    const heard = vi.fn()
    function Listener() { useChatShareChanges(heard); return null }
    server.use(
      http.get(PATH, () => HttpResponse.json({ link: null })),
      http.post(PATH, () => HttpResponse.json(LINK)),
      http.delete(PATH, () => new HttpResponse(null, { status: 204 })),
    )
    renderWithProviders(<><ShareChatButton sessionId="chat-1" isProcessing={false} /><Listener /></>)
    expect(await screen.findByRole("button", { name: "Share this chat" })).toBeInTheDocument()
    await waitFor(() => expect(share().link).toBeNull())

    await act(async () => { await share().setPublic(true) })
    expect(screen.getByRole("button", { name: "Public chat: anyone with the link can read it" })).toHaveTextContent("Public")
    expect(heard).toHaveBeenLastCalledWith({ sessionId: "chat-1", link: LINK })

    await act(async () => { await share().setPublic(false) })
    expect(screen.getByRole("button", { name: "Share this chat" })).toBeInTheDocument()
    expect(heard).toHaveBeenLastCalledWith({ sessionId: "chat-1", link: null })
  })

  it("reads again when a turn ends: the agent can share the chat in one", async () => {
    let link: typeof LINK | null = null
    server.use(http.get(PATH, () => HttpResponse.json({ link })))
    const view = renderWithProviders(<ShareChatButton sessionId="chat-1" isProcessing={false} />)
    await waitFor(() => expect(share().link).toBeNull())
    view.rerender(<ShareChatButton sessionId="chat-1" isProcessing />)
    link = LINK
    view.rerender(<ShareChatButton sessionId="chat-1" isProcessing={false} />)
    expect(await screen.findByText("Public")).toBeInTheDocument()
  })

  it("reads again when the window is back in focus and when the dialog opens: another tab can change it", async () => {
    let link: typeof LINK | null = null
    server.use(http.get(PATH, () => HttpResponse.json({ link })))
    const view = renderWithProviders(<ShareChatButton sessionId="chat-1" isProcessing={false} />)
    await waitFor(() => expect(share().link).toBeNull())
    // During a turn too.
    view.rerender(<ShareChatButton sessionId="chat-1" isProcessing />)
    link = LINK
    act(() => { window.dispatchEvent(new Event("focus")) })
    await screen.findByText("Public")
    link = null
    await userEvent.click(screen.getByTestId("share-chat"))
    expect(await screen.findByText("Share")).toBeInTheDocument()
  })

  it("never keeps saying private after a read that failed", async () => {
    let ok = true
    server.use(http.get(PATH, () => ok ? HttpResponse.json({ link: null }) : HttpResponse.json({ detail: "no" }, { status: 500 })))
    renderWithProviders(<ShareChatButton sessionId="chat-1" isProcessing={false} />)
    await waitFor(() => expect(share().link).toBeNull())
    ok = false
    act(() => { window.dispatchEvent(new Event("focus")) })
    await waitFor(() => expect(share().failed).toBe(true))
    expect(share().link).toBeUndefined()
  })

  it("keeps what it showed when a change fails", async () => {
    server.use(
      http.get(PATH, () => HttpResponse.json({ link: LINK })),
      http.delete(PATH, () => HttpResponse.json({ detail: "no" }, { status: 500 })),
    )
    renderWithProviders(<ShareChatButton sessionId="chat-1" isProcessing={false} />)
    await screen.findByText("Public")
    await act(async () => { await expect(share().setPublic(false)).rejects.toThrow() })
    expect(screen.getByText("Public")).toBeInTheDocument()
    expect(share().busy).toBe(false)
  })
})
