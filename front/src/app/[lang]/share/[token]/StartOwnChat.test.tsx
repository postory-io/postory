import { beforeEach, describe, expect, it, vi } from "vitest"
import { fireEvent, renderWithProviders, screen } from "@/test/render"
import { GUEST_START_PATH, StartOwnChatButton, USER_START_PATH } from "./StartOwnChat"

const auth = vi.hoisted(() => ({ isAuthenticated: false, isLoading: false }))
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => auth }))
const push = vi.hoisted(() => vi.fn())
vi.mock("next/navigation", async (original) => ({
  ...(await original<typeof import("next/navigation")>()),
  useRouter: () => ({ push }),
}))

const link = () => screen.getByRole("link", { name: "Start your own chat" })

/** A click whose navigation jsdom cannot do; says whether the page itself stopped it. */
function click(): boolean {
  let stopped = false
  const stop = (event: Event) => { stopped = event.defaultPrevented; event.preventDefault() }
  document.addEventListener("click", stop)
  fireEvent.click(link())
  document.removeEventListener("click", stop)
  return stopped
}

describe("StartOwnChatButton", () => {
  beforeEach(() => {
    push.mockClear()
    Object.assign(auth, { isAuthenticated: false, isLoading: false })
  })

  it("takes a guest to sign up", () => {
    const onStart = vi.fn()
    renderWithProviders(<StartOwnChatButton onStart={onStart} />)
    expect(link()).toHaveAttribute("href", GUEST_START_PATH)
    click()
    expect(onStart).toHaveBeenCalledExactlyOnceWith("guest")
  })

  it("takes a signed-in reader to their chats", () => {
    auth.isAuthenticated = true
    const onStart = vi.fn()
    renderWithProviders(<StartOwnChatButton onStart={onStart} />)
    expect(link()).toHaveAttribute("href", USER_START_PATH)
    click()
    expect(onStart).toHaveBeenCalledExactlyOnceWith("user")
  })

  it("holds a click made before the login is read, then goes once to the right page", () => {
    auth.isLoading = true
    const view = renderWithProviders(<StartOwnChatButton onStart={() => {}} />)
    expect(click()).toBe(true)
    expect(push).not.toHaveBeenCalled()

    Object.assign(auth, { isAuthenticated: true, isLoading: false })
    view.rerender(<StartOwnChatButton onStart={() => {}} />)
    view.rerender(<StartOwnChatButton onStart={() => {}} />)
    expect(push).toHaveBeenCalledExactlyOnceWith(USER_START_PATH)
  })
})
