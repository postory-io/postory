/** The post's one placing control: shut while the agent's turn runs, it says why on hover. */
import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { expect, it, vi } from "vitest"
import { renderWith } from "@/test/render/providers"
import { QueueSplitButton } from "./QueueSplitButton"

it("says why it is disabled on hover", async () => {
  const user = userEvent.setup()
  renderWith(<QueueSplitButton disabled disabledReason="Available when the agent finishes" />)
  const queue = screen.getByRole("button", { name: "Queue" })
  expect(queue).toBeDisabled()
  await user.hover(queue.parentElement!)
  expect((await screen.findAllByText("Available when the agent finishes")).length).toBeGreaterThan(0)
})

it("says nothing on hover while it can be pressed", async () => {
  const user = userEvent.setup()
  renderWith(<QueueSplitButton disabledReason="Available when the agent finishes" />)
  await user.hover(screen.getByRole("button", { name: "Queue" }).parentElement!)
  await new Promise((resolve) => setTimeout(resolve, 300))
  expect(screen.queryByText("Available when the agent finishes")).toBeNull()
})

it("runs Pick a time… once its menu has closed", async () => {
  const user = userEvent.setup()
  const onPickTime = vi.fn()
  renderWith(<QueueSplitButton onPickTime={onPickTime} />)
  await user.click(screen.getByRole("button", { name: "More ways to place this post" }))
  await user.click(await screen.findByRole("menuitem", { name: "Pick a time…" }))
  await waitFor(() => expect(onPickTime).toHaveBeenCalledTimes(1))
  expect(screen.queryByRole("menu")).toBeNull()
})

it("offers no Save as draft on a post that already is one", async () => {
  const user = userEvent.setup()
  renderWith(<QueueSplitButton onPickTime={vi.fn()} onPublishNow={vi.fn()} />)
  await user.click(screen.getByRole("button", { name: "More ways to place this post" }))
  expect(await screen.findByRole("menuitem", { name: "Pick a time…" })).toBeInTheDocument()
  expect(screen.queryByRole("menuitem", { name: "Save as draft" })).toBeNull()
  expect(screen.queryByRole("separator")).toBeNull()
})

it("is Schedule, never Queue, when a channel's posting slots are off", async () => {
  const user = userEvent.setup()
  const onPickTime = vi.fn()
  const onQueue = vi.fn()
  renderWith(<QueueSplitButton slotsOff onQueue={onQueue} onPickTime={onPickTime} onPublishNow={vi.fn()} />)
  expect(screen.queryByRole("button", { name: "Queue" })).toBeNull()
  await user.click(screen.getByRole("button", { name: "Schedule" }))
  expect(onPickTime).toHaveBeenCalledTimes(1)
  expect(onQueue).not.toHaveBeenCalled()
  await user.click(screen.getByRole("button", { name: "More ways to place this post" }))
  expect(await screen.findByRole("menuitem", { name: "Publish now…" })).toBeInTheDocument()
  expect(screen.queryByRole("menuitem", { name: "Pick a time…" })).toBeNull()
})

// The time Queue takes is on the button before the click; each account's on hover.
it("names the slot Queue takes, and says where on hover", async () => {
  const user = userEvent.setup()
  const onQueue = vi.fn()
  renderWith(<QueueSplitButton onQueue={onQueue} queueTime="Tue 9:30 AM" queueHint="Next free slot: Tue 9:30 AM · Threads" />)
  const queue = screen.getByRole("button", { name: "Queue · Tue 9:30 AM" })
  await user.hover(queue.parentElement!)
  expect((await screen.findAllByText("Next free slot: Tue 9:30 AM · Threads")).length).toBeGreaterThan(0)
  await user.click(queue)
  expect(onQueue).toHaveBeenCalledTimes(1)
})

it("names no slot once queued or with slots off", () => {
  renderWith(<><QueueSplitButton queued queueTime="Tue 9:30 AM" /><QueueSplitButton slotsOff queueTime="Tue 9:30 AM" /></>)
  expect(screen.getByRole("button", { name: "Reschedule" })).toBeInTheDocument()
  expect(screen.getByRole("button", { name: "Schedule" })).toBeInTheDocument()
  expect(screen.queryByText(/Tue 9:30/)).toBeNull()
})
