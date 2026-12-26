/** Add a comment under a published post: which accounts, how long it may be, when it goes out. */
import { toast } from "sonner"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { networksCatalog } from "@/test/factories/networks"
import { renderWithProviders as render, screen, userEvent, waitFor } from "@/test/render"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { ApiError } from "@/services/api"
import { addCommentOnPlatform, stopCommentOnPlatform, type PlatformDelivery } from "@/services/platformDeletions"
import { AddCommentDialog } from "./AddCommentDialog"

vi.mock("@/services/platformDeletions", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/platformDeletions")>()),
  addCommentOnPlatform: vi.fn(),
  stopCommentOnPlatform: vi.fn(),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

const delivery = (over: Partial<PlatformDelivery>): PlatformDelivery => ({
  delivery_kind: "direct", delivery_id: "dx", connection_id: "cx", platform: "x", username: "alice",
  capability: "available", status: "published", parts_total: 1, parts_deleted: 0, failure_code: null,
  comment_capability: "available", comment_limit: 280, next_part_at: null, ...over,
})
const X = delivery({})
const BLUESKY = delivery({ delivery_id: "db", connection_id: "cb", platform: "bluesky", username: "alice.bsky.social", comment_limit: 20 })
const LINKEDIN = delivery({ delivery_id: "dl", connection_id: "cl", platform: "linkedin", username: "Alice", comment_capability: "unsupported", comment_limit: null })

function open(deliveries: PlatformDelivery[]) {
  const onOpenChange = vi.fn()
  const onAdded = vi.fn()
  render(<AddCommentDialog postId="p1" deliveries={deliveries} onOpenChange={onOpenChange} onAdded={onAdded} />)
  return { onOpenChange, onAdded }
}
const submit = () => screen.getByTestId("add-comment-submit")

beforeEach(() => {
  vi.clearAllMocks()
  setNetworksCatalog(networksCatalog())
  vi.mocked(addCommentOnPlatform).mockResolvedValue({
    deliveries: [], added: [{ delivery_id: "dx", goes_out_at: new Date().toISOString() }], skipped: [],
  })
})

describe("AddCommentDialog", () => {
  it("ticks every account that takes a comment; one that cannot is off, with why", async () => {
    const { onAdded, onOpenChange } = open([X, BLUESKY, LINKEDIN])
    const [x, bluesky, linkedin] = screen.getAllByRole("checkbox")
    expect(x).toBeChecked()
    expect(bluesky).toBeChecked()
    expect(linkedin).not.toBeChecked()
    expect(linkedin).toBeDisabled()
    expect(linkedin.closest("li")?.textContent).toMatch(/LinkedIn.*LinkedIn/)

    expect(submit()).toBeDisabled()
    await userEvent.type(screen.getByTestId("add-comment-text"), " The link ")
    await userEvent.click(submit())
    expect(addCommentOnPlatform).toHaveBeenCalledWith("p1", { text: "The link", delaySeconds: 0, deliveryIds: ["dx", "db"] })
    await waitFor(() => expect(onAdded).toHaveBeenCalledOnce())
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(toast.success).toHaveBeenCalledWith("The comment goes out now", { description: undefined })
  })

  it("counts against the strictest ticked account, and sends to the ticked ones alone", async () => {
    open([X, BLUESKY])
    await userEvent.type(screen.getByTestId("add-comment-text"), "Longer than twenty letters")
    expect(screen.getByTestId("part-counter")).toHaveTextContent("26 / 20")
    expect(submit()).toBeDisabled()

    await userEvent.click(screen.getAllByRole("checkbox")[1])
    expect(screen.getByTestId("part-counter")).toHaveTextContent("26 / 280")
    await userEvent.click(submit())
    expect(vi.mocked(addCommentOnPlatform).mock.calls[0][1].deliveryIds).toEqual(["dx"])
  })

  it("lists no account when there is one, and sends the wait it was given", async () => {
    const at = new Date(Date.now() + 5 * 60_000)
    vi.mocked(addCommentOnPlatform).mockResolvedValue({ deliveries: [], added: [{ delivery_id: "dx", goes_out_at: at.toISOString() }], skipped: [] })
    open([X])
    expect(screen.queryByRole("checkbox")).toBeNull()
    await userEvent.type(screen.getByTestId("add-comment-text"), "Later")
    await userEvent.click(screen.getByTestId("part-delay-trigger"))
    await userEvent.click(await screen.findByTestId("part-delay-preset-300"))
    await userEvent.click(submit())
    expect(vi.mocked(addCommentOnPlatform).mock.calls[0][1].delaySeconds).toBe(300)
    await waitFor(() => expect(vi.mocked(toast.success).mock.calls[0][0]).toMatch(/^The comment goes out at .*\d:\d\d/))
  })

  it("names the account it was not added on, and stays open when none took it", async () => {
    vi.mocked(addCommentOnPlatform).mockResolvedValue({ deliveries: [], added: [], skipped: [{ delivery_id: "dx", reason: "stopped" }] })
    const { onAdded, onOpenChange } = open([X])
    await userEvent.type(screen.getByTestId("add-comment-text"), "Hi")
    await userEvent.click(submit())
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't add the comment", { description: "Not added: @alice on X" }))
    expect(onAdded).not.toHaveBeenCalled()
    expect(onOpenChange).not.toHaveBeenCalled()
  })

  it("says of one post its own reason, never that its network takes no comments", () => {
    open([X, delivery({ delivery_id: "dt", platform: "threads", comment_capability: "unsupported", comment_refusal: "ghost" })])
    expect(screen.getByText("Can't comment on a ghost post")).toBeInTheDocument()
  })

  it("says why the server refused and keeps the text", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {})
    vi.mocked(addCommentOnPlatform).mockRejectedValue(new ApiError(409, "This post takes no comment now; each delivery says why.", {
      body: { code: "comment_not_possible", deliveries: [{ delivery_id: "dx", code: "deleted" }] },
    }))
    const { onOpenChange } = open([X])
    await userEvent.type(screen.getByTestId("add-comment-text"), "Hi")
    await userEvent.click(submit())
    await waitFor(() => expect(vi.mocked(toast.error).mock.calls[0]).toEqual(["Couldn't add the comment", { description: "Already deleted" }]))
    expect(screen.getByTestId("add-comment-text")).toHaveValue("Hi")
    expect(onOpenChange).not.toHaveBeenCalled()
    logged.mockRestore()
  })

  it("shows a comment that waits, on one account too, and Don't send stops it", async () => {
    const waits = { ...X, next_part_at: new Date(Date.now() + 29 * 60_000).toISOString(), comment_waits: true }
    vi.mocked(stopCommentOnPlatform).mockResolvedValue([X])
    const { onAdded, onOpenChange } = open([waits])
    expect(await screen.findByText("comment in 29 min")).toBeInTheDocument()

    await userEvent.click(screen.getByTestId("add-comment-stop"))
    expect(stopCommentOnPlatform).toHaveBeenCalledWith("p1", "dx")
    await waitFor(() => expect(screen.queryByTestId("add-comment-stop")).not.toBeInTheDocument())
    expect(onAdded).toHaveBeenCalledOnce()
    expect(onOpenChange).not.toHaveBeenCalled() // the dialog stays: another one can be written
  })
})
