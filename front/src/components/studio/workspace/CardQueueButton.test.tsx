/** A board card's Queue shows the one time the queue takes, read from the server's rule. */
import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, expect, it, vi } from "vitest"
import { renderWith } from "@/test/render/providers"
import { CardQueueButton, CHECK_TIMEOUT_MS } from "./CardQueueButton"

const fetchQueueTime = vi.hoisted(() => vi.fn())
vi.mock("@/services/studioPlan", () => ({ fetchQueueTime }))
const toast = vi.hoisted(() => Object.assign(vi.fn(), { error: vi.fn() }))
vi.mock("sonner", () => ({ toast }))

const accounts = [
  { id: "a1", platform: "twitter", platform_username: "ana" },
  { id: "a2", platform: "threads", platform_username: "ana" },
] as never
const SAT = "2026-11-28T08:00:00Z"
const MON = "2026-11-30T08:00:00Z"
const one = (at: string, ids = ["a1"]) => ({ at, times: ids.map((connectionId) => ({ connectionId, at })) })

beforeEach(() => {
  fetchQueueTime.mockReset()
  toast.mockReset()
  toast.error.mockReset()
})

it("shows the time the server's queue rule gives, read for the card's accounts", async () => {
  fetchQueueTime.mockResolvedValue(one(SAT))
  renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" />)
  expect(screen.getByRole("button", { name: "Queue" })).toBeInTheDocument()
  expect(await screen.findByRole("button", { name: /^Queue · / })).toBeInTheDocument()
  expect(fetchQueueTime).toHaveBeenCalledWith("s1", "p1", ["a1"])
})

it("shows no one time when the accounts' times differ, each one's on hover", async () => {
  const user = userEvent.setup()
  fetchQueueTime.mockResolvedValue({ at: null, times: [{ connectionId: "a1", at: SAT }, { connectionId: "a2", at: MON }] })
  renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1", "a2"]} accounts={accounts} version="0" />)
  await waitFor(() => expect(fetchQueueTime).toHaveBeenCalled())
  const queue = screen.getByRole("button", { name: "Queue" })
  await user.hover(queue.parentElement!)
  expect((await screen.findAllByText(/^Next free slot: X Sat .* · Threads Mon /)).length).toBeGreaterThan(0)
})

it("does not read while a turn still writes the card", async () => {
  fetchQueueTime.mockResolvedValue(one(SAT))
  const view = renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" active={false} />)
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(fetchQueueTime).not.toHaveBeenCalled()
  view.rerender(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" />)
  expect(await screen.findByRole("button", { name: /^Queue · / })).toBeInTheDocument()
})

it("reads again when the version changes or the window is back, and not for a queued card", async () => {
  fetchQueueTime.mockResolvedValue(one(SAT))
  const view = renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" />)
  await screen.findByRole("button", { name: /^Queue · / })
  view.rerender(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="1" />)
  await waitFor(() => expect(fetchQueueTime).toHaveBeenCalledTimes(2))
  window.dispatchEvent(new Event("focus"))
  await waitFor(() => expect(fetchQueueTime).toHaveBeenCalledTimes(3))
  view.rerender(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="2" queued />)
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(fetchQueueTime).toHaveBeenCalledTimes(3)
})

it("queues when the fresh read on the click still gives the time shown", async () => {
  const user = userEvent.setup()
  const onQueue = vi.fn()
  fetchQueueTime.mockResolvedValue(one(SAT))
  renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" onQueue={onQueue} />)
  await user.click(await screen.findByRole("button", { name: /^Queue · Sat/ }))
  await waitFor(() => expect(onQueue).toHaveBeenCalledTimes(1))
  expect(fetchQueueTime).toHaveBeenCalledTimes(2)
  expect(toast).not.toHaveBeenCalled()
})

it("shows and tells a time moved since the read, and sends nothing", async () => {
  const user = userEvent.setup()
  const onQueue = vi.fn()
  fetchQueueTime.mockResolvedValueOnce(one(SAT)).mockResolvedValue(one(MON))
  renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" onQueue={onQueue} />)
  await user.click(await screen.findByRole("button", { name: /^Queue · Sat/ }))
  expect(await screen.findByRole("button", { name: /^Queue · Mon/ })).toBeInTheDocument()
  expect(toast).toHaveBeenCalledWith(expect.stringMatching(/^The next free slot is now Mon /))
  expect(onQueue).not.toHaveBeenCalled()
  await user.click(screen.getByRole("button", { name: /^Queue · Mon/ }))
  await waitFor(() => expect(onQueue).toHaveBeenCalledTimes(1))
})

it("sends nothing when the click's fresh read fails, tells it, and the next click queues the shown time", async () => {
  const user = userEvent.setup()
  const onQueue = vi.fn()
  fetchQueueTime.mockResolvedValueOnce(one(SAT)).mockRejectedValueOnce(new Error("503")).mockResolvedValue(one(SAT))
  renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" onQueue={onQueue} />)
  await user.click(await screen.findByRole("button", { name: /^Queue · Sat/ }))
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't check the next free slot. Try again."))
  expect(onQueue).not.toHaveBeenCalled()
  const button = screen.getByRole("button", { name: /^Queue · Sat/ })
  expect(button).toBeEnabled()
  await user.click(button)
  await waitFor(() => expect(onQueue).toHaveBeenCalledTimes(1))
})

it("sends nothing when the click's fresh read does not answer in time", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  try {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    const onQueue = vi.fn()
    fetchQueueTime.mockResolvedValueOnce(one(SAT)).mockReturnValueOnce(new Promise(() => {}))
    renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" onQueue={onQueue} />)
    await user.click(await screen.findByRole("button", { name: /^Queue · Sat/ }))
    await vi.advanceTimersByTimeAsync(CHECK_TIMEOUT_MS)
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1))
    expect(onQueue).not.toHaveBeenCalled()
  } finally {
    vi.useRealTimers()
  }
})

it("shows and tells the time on a click before the first read landed, and sends nothing", async () => {
  const user = userEvent.setup()
  const onQueue = vi.fn()
  fetchQueueTime.mockReturnValueOnce(new Promise(() => {})).mockResolvedValue(one(SAT))
  renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" onQueue={onQueue} />)
  await user.click(screen.getByRole("button", { name: "Queue" }))
  expect(await screen.findByRole("button", { name: /^Queue · Sat/ })).toBeInTheDocument()
  expect(toast).toHaveBeenCalledWith(expect.stringMatching(/^The next free slot is now Sat /))
  expect(onQueue).not.toHaveBeenCalled()
})

it("sends nothing when the click's fresh read finds no free slot, tells it, and drops the shown time", async () => {
  const user = userEvent.setup()
  const onQueue = vi.fn()
  fetchQueueTime.mockResolvedValueOnce(one(SAT)).mockResolvedValue({ at: null, times: [] })
  renderWith(<CardQueueButton sessionId="s1" postId="p1" accountIds={["a1"]} accounts={accounts} version="0" onQueue={onQueue} />)
  await user.click(await screen.findByRole("button", { name: /^Queue · Sat/ }))
  await waitFor(() => expect(toast).toHaveBeenCalledWith("No free slot on these accounts. Pick a time instead."))
  expect(await screen.findByRole("button", { name: "Queue" })).toBeInTheDocument()
  expect(onQueue).not.toHaveBeenCalled()
  expect(toast.error).not.toHaveBeenCalled()
})
