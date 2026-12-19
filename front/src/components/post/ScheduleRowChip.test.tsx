/**
 * One delivery chip has to tell the truth about that delivery.
 *
 * Before this, every row rendered as "<Status> · <date>": a failed delivery hid
 * its reason, a row on a dead / paused / suspended connection still read
 * "Scheduled", a thread that died mid-chain never said part 1 was already live,
 * and a reminder could only be closed by letting Postory post it.
 */
import { describe, expect, test, vi } from "vitest"

import {
  expiredConnector,
  failedScheduledPost,
  makeScheduledPost,
  makeThreadPost,
  makeXConnector,
  pausedConnector,
  reminderScheduledPost,
  suspendedConnector,
} from "@/test/factories"
import { renderWithProviders, screen, userEvent, within } from "@/test/render"
import {
  deleteScheduledPost,
  updateScheduledPost,
} from "@/services/scheduled-posts"

import { ApiError } from "@/services/apiError"

import { ScheduleRowChip } from "./ScheduleRowChip"
import { hintOf } from "@/test/support/hint"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/scheduled-posts", () => ({
  updateScheduledPost: vi.fn().mockResolvedValue({}),
  deleteScheduledPost: vi.fn().mockResolvedValue(undefined),
}))

const alice = makeXConnector({ platform_username: "alice" })

function renderChip(
  props: Partial<React.ComponentProps<typeof ScheduleRowChip>> = {},
) {
  const onOpen = vi.fn()
  const onUpdated = vi.fn()
  const result = renderWithProviders(
    <ScheduleRowChip
      row={props.row ?? makeScheduledPost({ socialConnectionId: alice.id })}
      post={props.post}
      isHistory={props.isHistory}
      connector={"connector" in props ? props.connector : alice}
      onOpen={onOpen}
      onUpdated={onUpdated}
    />,
  )
  return { ...result, onOpen, onUpdated }
}

describe("a healthy scheduled row", () => {
  test("is only the chip — no reason line, no actions", () => {
    renderChip()
    expect(screen.getByText("Scheduled")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument()
    expect(screen.queryByText(/Needs reconnect|Held ·/)).not.toBeInTheDocument()
  })

  test("clicking it opens the delivery for that account", async () => {
    const { onOpen } = renderChip()
    await userEvent.click(screen.getByText("Scheduled"))
    expect(onOpen).toHaveBeenCalledTimes(1)
  })
})

describe("a failed row", () => {
  const row = failedScheduledPost("auth", {
    socialConnectionId: alice.id,
  })

  test("shows the reason worded from its code, its full text on hover when it is cut off", () => {
    renderChip({ row })
    const reason = screen.getByText("Reconnect this channel, then retry.")
    expect(hintOf(reason)).toBeNull()
    Object.defineProperty(reason, "scrollWidth", { configurable: true, value: 400 })
    Object.defineProperty(reason, "clientWidth", { configurable: true, value: 200 })
    expect(hintOf(reason)).toBe("Reconnect this channel, then retry.")
  })

  test("a row refused for a deleted gallery file reads Needs new media, as the card's cap does", () => {
    renderChip({ row: failedScheduledPost("media_unavailable", { socialConnectionId: alice.id }) })
    expect(screen.getByText("Needs new media")).toBeInTheDocument()
    expect(screen.queryByText("Failed")).not.toBeInTheDocument()
  })

  test("a row with no known code reads the generic line, never server text", () => {
    renderChip({ row: failedScheduledPost(null, { socialConnectionId: alice.id }) })
    expect(screen.getByText("Publishing failed. Try publishing again.")).toBeInTheDocument()
  })

  test("Retry re-arms the row a minute out", async () => {
    const { onUpdated } = renderChip({ row })
    const before = Date.now()
    await userEvent.click(screen.getByRole("button", { name: "Retry" }))
    expect(updateScheduledPost).toHaveBeenCalledTimes(1)
    const [id, payload] = vi.mocked(updateScheduledPost).mock.calls[0]
    expect(id).toBe(row.id)
    const armedAt = new Date(payload.scheduledAt as string).getTime()
    expect(armedAt).toBeGreaterThanOrEqual(before + 55_000)
    expect(armedAt).toBeLessThanOrEqual(Date.now() + 65_000)
    expect(onUpdated).toHaveBeenCalled()
  })

  test("a refused Retry toasts the server's sentence, never the request line", async () => {
    const { toast } = await import("sonner")
    vi.mocked(updateScheduledPost).mockRejectedValueOnce(
      new ApiError(400, "An image or video on this post is no longer available.", {
        method: "PATCH",
        endpoint: `/api/v1/scheduled-posts/${row.id}`,
      }),
    )
    renderChip({ row })
    await userEvent.click(screen.getByRole("button", { name: "Retry" }))
    expect(toast.error).toHaveBeenCalledWith("Couldn’t retry that delivery", {
      description: "An image or video on this post is no longer available.",
    })
  })

  test("a Retry refused as superseded reloads the card so its stale Retry goes", async () => {
    vi.mocked(updateScheduledPost).mockRejectedValueOnce(
      new ApiError(409, "A later delivery to this account went out.", {
        method: "PATCH",
        endpoint: `/api/v1/scheduled-posts/${row.id}`,
        body: { detail: "A later delivery to this account went out.", code: "delivery_superseded" },
      }),
    )
    const { onUpdated } = renderChip({ row })
    await userEvent.click(screen.getByRole("button", { name: "Retry" }))
    expect(onUpdated).toHaveBeenCalled()
  })

  test("any other refused Retry leaves the card as it is", async () => {
    vi.mocked(updateScheduledPost).mockRejectedValueOnce(
      new ApiError(400, "An image or video on this post is no longer available."),
    )
    const { onUpdated } = renderChip({ row })
    await userEvent.click(screen.getByRole("button", { name: "Retry" }))
    expect(onUpdated).not.toHaveBeenCalled()
  })

  test("Remove asks first, then deletes the row", async () => {
    const { onUpdated } = renderChip({ row })
    await userEvent.click(screen.getByRole("button", { name: "Remove" }))
    expect(deleteScheduledPost).not.toHaveBeenCalled()
    const dialog = screen.getByRole("alertdialog")
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove" }))
    expect(deleteScheduledPost).toHaveBeenCalledWith(row.id)
    expect(onUpdated).toHaveBeenCalled()
  })

  test("a thread that died mid-chain says how much is already live", () => {
    const post = makeThreadPost([{ content: "1" }, { content: "2" }, { content: "3" }])
    renderChip({
      row: failedScheduledPost("Platform rejected part 2", {
        socialConnectionId: alice.id,
        publishedPartCount: 1,
      }),
      post,
    })
    expect(screen.getByText("1 of 3 parts posted")).toBeInTheDocument()
  })

  test("the part count follows that account's own version", () => {
    const post = makeThreadPost([{ content: "1" }, { content: "2" }, { content: "3" }], {
      perConnectionSettings: { [alice.id]: { partsOverride: ["a1", "a2"] } },
    })
    renderChip({
      row: failedScheduledPost("nope", {
        socialConnectionId: alice.id,
        publishedPartCount: 1,
      }),
      post,
    })
    expect(screen.getByText("1 of 2 parts posted")).toBeInTheDocument()
  })

  // The row is the only record of the parts that DID go out, so the API refuses
  // to delete it (409) and says to cancel instead. Offering Remove here could
  // only ever error, under a confirm that promised it would work.
  test("a row holding live parts is cancelled, never removed", async () => {
    const row = failedScheduledPost("nope", {
      socialConnectionId: alice.id,
      publishedPartCount: 2,
    })
    const { onUpdated } = renderChip({ row })
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull()

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }))
    const dialog = screen.getByRole("alertdialog")
    expect(dialog.textContent).toContain("already live")

    await userEvent.click(within(dialog).getByRole("button", { name: "Stop the rest" }))
    expect(deleteScheduledPost).not.toHaveBeenCalled()
    expect(updateScheduledPost).toHaveBeenCalledWith(row.id, { status: "cancelled" })
    expect(onUpdated).toHaveBeenCalled()
  })
})

describe("a row whose connection can't deliver", () => {
  test("a dead token asks for a reconnect and links to /accounts", () => {
    renderChip({ connector: expiredConnector({ platform_username: "alice" }) })
    const link = screen.getByRole("link", { name: "Needs reconnect" })
    expect(link).toHaveAttribute("href", "/settings/channels")
  })


  test("a published row is history — it is not flagged as held", () => {
    renderChip({
      row: makeScheduledPost({ status: "published", socialConnectionId: alice.id }),
      connector: expiredConnector(),
    })
    expect(screen.queryByText("Needs reconnect")).not.toBeInTheDocument()
  })
})

describe("a reminder row", () => {
  test("can be closed out by hand from the card", async () => {
    const row = reminderScheduledPost({ socialConnectionId: alice.id })
    renderChip({ row })
    await userEvent.click(screen.getByRole("button", { name: "Mark as published" }))
    expect(updateScheduledPost).toHaveBeenCalledWith(row.id, { status: "published" })

    await userEvent.click(screen.getByRole("button", { name: "Skip" }))
    expect(updateScheduledPost).toHaveBeenCalledWith(row.id, { status: "skipped" })
  })

  test("an auto row gets no reminder actions", () => {
    renderChip({ row: makeScheduledPost({ mode: "auto", socialConnectionId: alice.id }) })
    expect(screen.queryByRole("button", { name: "Mark as published" })).not.toBeInTheDocument()
  })
})

describe("the same rows under an archived post", () => {
  const row = failedScheduledPost("client_error", {
    socialConnectionId: alice.id,
    publishedPartCount: 1,
  })

  test("still say what happened", () => {
    renderChip({ row, isHistory: true, post: makeThreadPost([{ content: "1" }, { content: "2" }]) })
    expect(screen.getByText("The platform rejected this post. Check its text and media, then retry.")).toBeInTheDocument()
    expect(screen.getByText("1 of 2 parts posted")).toBeInTheDocument()
  })

  test("but cannot be re-armed — PATCH scheduledAt would deliver an archived post", () => {
    renderChip({ row, isHistory: true })
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Remove" })).not.toBeInTheDocument()
  })

  test("and a hold on the connection is not offered as a fix", () => {
    renderChip({ isHistory: true, connector: pausedConnector({ platform_username: "alice" }) })
    expect(screen.queryByText(/Held ·/)).not.toBeInTheDocument()
  })

  test("a reminder left on an archived post gets no close-out actions", () => {
    renderChip({
      row: reminderScheduledPost({ socialConnectionId: alice.id }),
      isHistory: true,
    })
    expect(screen.queryByRole("button", { name: "Mark as published" })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Skip" })).not.toBeInTheDocument()
  })
})

/**
 * A row an AI app approved is FROZEN: the publisher sends the snapshot the user
 * agreed to and ignores the draft, so a chip that stays silent about it lets the
 * user edit the draft, see the edit on the card, and get the old text posted.
 */
describe("a row approved through an AI app", () => {
  const approvedRow = (appName: string | null = "Claude") =>
    makeScheduledPost({
      socialConnectionId: alice.id,
      createdVia: "mcp",
      // The draft has moved on since the approval — that is the whole point.
      postContent: "the edited draft",
      postParts: ["the edited draft"],
      approvedDelivery: {
        confirmedAt: "2026-09-13T09:00:00Z",
        parts: [
          { content: "the approved text", mediaIds: [] },
          { content: "approved part 2", mediaIds: [] },
        ],
        content: "the approved text",
        isThread: true,
        topicTag: null,
        communityId: null,
        shareWithFollowers: true,
        isGhost: false,
        source: "mcp",
        clientKind: "ai_app",
        clientLabel: appName,
      },
    })

  test("names the app and says the approved copy is what goes out", () => {
    renderChip({ row: approvedRow() })

    expect(screen.getByText("Scheduled by Claude")).toBeInTheDocument()
    expect(
      screen.getByText(
        "Sends this copy as scheduled. Edit the post here in Postory and your edit goes out instead.",
      ),
    ).toBeInTheDocument()
  })

  test("with thread parts already live, says an edit won't change the rest", () => {
    renderChip({
      row: { ...approvedRow(), status: "failed", publishedPartCount: 1 },
    })

    expect(
      screen.getByText(
        "Part of this is already live. The rest goes out as approved, and editing the post won’t change it.",
      ),
    ).toBeInTheDocument()
    expect(
      screen.queryByText(
        "Sends this copy as scheduled. Edit the post here in Postory and your edit goes out instead.",
      ),
    ).not.toBeInTheDocument()
  })

  test.each(["cancelled", "skipped", "published"] as const)(
    "a %s approved row drops the approved block and Cancel send",
    (status) => {
      renderChip({ row: { ...approvedRow(), status } })

      expect(screen.queryByText(/Scheduled by/)).not.toBeInTheDocument()
      expect(screen.queryByText("Will send")).not.toBeInTheDocument()
      expect(screen.queryByRole("button", { name: "Cancel send" })).not.toBeInTheDocument()
    },
  )

  test("says 'an AI agent' when the grant no longer resolves to a name", () => {
    renderChip({ row: approvedRow(null) })

    expect(screen.getByText("Scheduled by an AI agent")).toBeInTheDocument()
  })

  test("a TikTok row the user confirmed in Postory (source web) says no AI agent scheduled it", () => {
    const row = approvedRow(null)
    renderChip({ row: { ...row, createdVia: "web", approvedDelivery: { ...row.approvedDelivery!, source: "web", clientKind: null } } })

    expect(screen.queryByText(/Scheduled by/)).not.toBeInTheDocument()
    expect(
      screen.queryByText(
        "Sends this copy as scheduled. Edit the post here in Postory and your edit goes out instead.",
      ),
    ).not.toBeInTheDocument()
  })

  test("offers Cancel send, and cancelling stops the delivery and returns the post to Drafts", async () => {
    const row = approvedRow()
    const { onUpdated } = renderChip({ row })

    await userEvent.click(screen.getByRole("button", { name: "Cancel send" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(
      within(dialog).getByText("Cancel this approved send?"),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText(
        "Nothing will be published to this channel. If no other send of this post is queued or already out, the post goes back to Drafts.",
      ),
    ).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel send" }))

    expect(updateScheduledPost).toHaveBeenCalledWith(row.id, {
      status: "cancelled",
      returnToDraft: true,
    })
    expect(onUpdated).toHaveBeenCalled()
  })

  test("a web-created row says nothing about approvals", () => {
    renderChip({ row: makeScheduledPost({ socialConnectionId: alice.id }) })

    expect(screen.queryByText(/Scheduled by/)).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Cancel send" })).not.toBeInTheDocument()
  })
})

describe("a publishing row", () => {
  const uploading = makeScheduledPost({ socialConnectionId: alice.id, status: "publishing", deliveryStage: "uploading" })

  test("says what its upload waits on", () => {
    renderChip({ row: { ...uploading, socialConnectionPlatform: "youtube" } })
    expect(screen.getByTestId("schedule-chip-stage")).not.toHaveTextContent(/Cancellation requested/)
  })

  test("a stop asked for meanwhile says so, in place of the upload's stage", () => {
    renderChip({ row: { ...uploading, socialConnectionPlatform: "youtube", cancelRequestedAt: "2026-11-25T18:00:00Z" } })
    expect(screen.getByTestId("schedule-chip-stage")).toHaveTextContent(
      "Cancellation requested. Publishing was already in progress, so this post may still go live.",
    )
  })
})
