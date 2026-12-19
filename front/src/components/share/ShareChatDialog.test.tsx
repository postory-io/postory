import { describe, expect, it, vi } from "vitest"
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render"
import type { useChatShare } from "@/hooks/useChatShare"
import { ShareChatDialog } from "./ShareChatDialog"

const toast = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }))
vi.mock("sonner", async (original) => ({ ...(await original<typeof import("sonner")>()), toast }))

type Share = ReturnType<typeof useChatShare>
const LINK = { url: "https://postory.io/share/tok", created_at: "2026-12-12T10:00:00Z" }

const share = (over: Partial<Share>): Share => ({
  link: null, isPublic: !!over.link, failed: false, busy: false,
  setPublic: vi.fn().mockResolvedValue(null), retry: vi.fn().mockResolvedValue(undefined), ...over,
})
const dialog = (value: Share) => <ShareChatDialog open onOpenChange={() => {}} share={value} />
const show = (over: Partial<Share>) => {
  const value = share(over)
  return { value, view: renderWithProviders(dialog(value)) }
}

describe("ShareChatDialog", () => {
  it("waits for who can see the chat before it offers a choice", () => {
    show({ link: undefined })
    expect(screen.getByRole("status", { name: "Loading" })).toBeInTheDocument()
    expect(screen.queryByRole("radio")).toBeNull()
  })

  it("says a failed read, reads again on Try again and keeps the focus in the window", async () => {
    const { value } = show({ link: undefined, failed: true })
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't load who can see this chat.")
    await userEvent.click(screen.getByRole("button", { name: "Try again" }))
    expect(value.retry).toHaveBeenCalledOnce()
    expect(document.activeElement).not.toBe(document.body)
  })

  it("makes a private chat public at once", async () => {
    const { value, view } = show({})
    expect(screen.getByRole("radio", { name: /Private/ })).toBeChecked()
    expect(screen.queryByLabelText("Chat link")).toBeNull()
    await userEvent.click(screen.getByRole("radio", { name: /Public/ }))
    expect(value.setPublic).toHaveBeenCalledExactlyOnceWith(true)

    view.rerender(dialog(share({ link: LINK })))
    expect(screen.getByLabelText("Chat link")).toHaveValue(LINK.url)
    expect(screen.getByRole("link", { name: "Open" })).toHaveAttribute("href", LINK.url)
  })

  it("asks before it ends the link, and Keep public changes nothing", async () => {
    const { value } = show({ link: LINK })
    await userEvent.click(screen.getByRole("radio", { name: /Private/ }))
    expect(value.setPublic).not.toHaveBeenCalled()
    expect(screen.getByRole("alert")).toHaveTextContent("this link stops working for good")

    await userEvent.click(screen.getByRole("button", { name: "Keep public" }))
    const open = screen.getByRole("radio", { name: /Public/ })
    expect(open).toBeChecked()
    expect(open).toHaveFocus()

    await userEvent.click(screen.getByRole("radio", { name: /Private/ }))
    await userEvent.click(screen.getByRole("button", { name: "Make private" }))
    expect(value.setPublic).toHaveBeenCalledExactlyOnceWith(false)
    expect(screen.getByRole("radio", { name: /Private/ })).toHaveFocus()
  })

  it("says a change that failed and shows the chat as it still is", async () => {
    show({ link: LINK, setPublic: vi.fn().mockRejectedValue(new Error("down")) })
    await userEvent.click(screen.getByRole("radio", { name: /Private/ }))
    await userEvent.click(screen.getByRole("button", { name: "Make private" }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't change who can see this chat", expect.anything()))
    expect(screen.getByRole("radio", { name: /Public/ })).toBeChecked()
    expect(screen.getByLabelText("Chat link")).toHaveValue(LINK.url)
  })

  it("copies the link, and says when the browser refuses", async () => {
    const user = userEvent.setup()
    const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValueOnce().mockRejectedValueOnce(new Error("denied"))
    show({ link: LINK })
    await user.click(screen.getByRole("button", { name: "Copy" }))
    expect(write).toHaveBeenCalledWith(LINK.url)
    expect(toast.success).toHaveBeenCalledWith("Link copied")
    await user.click(screen.getByRole("button", { name: "Copy" }))
    expect(toast.error).toHaveBeenCalledWith("Couldn't copy the link. Select it in the field and copy it.")
  })
})
