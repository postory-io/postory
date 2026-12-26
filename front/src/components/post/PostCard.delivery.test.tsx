/**
 * What a posts-list card says it is, and what it lets you do.
 *
 * The card's "identity" (one account / multi-account / archived history) decides
 * the text it shows and which destructive actions ask first. Each case here is one a user reaches from the composer: cancel one
 * account's delivery, write a per-account version, publish and archive.
 */
import { beforeEach, describe, expect, test, vi } from "vitest"

import {
  cancelledScheduledPost,
  makeConnector,
  makePost,
  makeScheduledPost,
  makeThreadPost,
  makeXConnector,
  publishedScheduledPost,
} from "@/test/factories"
import { renderWithProviders, screen, userEvent, within } from "@/test/render"
import { listCardVocabulary, type ListTab } from "@/app/[lang]/(protected)/calendar/_lib/list/listCardVocabulary"
import { deletePost, unschedulePost, updatePostStatus } from "@/services/posts"
import { listPostRows } from "@/services/scheduled-posts"
import type { ConnectorResponse } from "@/types/connector"
import type { Post, PostStatus } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

import { resetPostFailureGroups } from "./PostFailureGroupSource"
import { PostCard } from "./PostCard"

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({
    user: { id: "u1", name: "Tester", avatar_url: null },
    refreshUser: vi.fn().mockResolvedValue(undefined),
  }),
}))
vi.mock("@/hooks/useReferenceData", () => ({
  useReferenceData: () => ({ data: undefined }),
}))
vi.mock("@/services/posts", () => ({
  getPost: vi.fn(async (_id: string) => makePost({ id: _id })),
  updatePost: vi.fn(async (_id: string) => makePost({ id: _id })),
  updatePostStatus: vi.fn().mockResolvedValue(undefined),
  unschedulePost: vi.fn().mockResolvedValue(undefined),
  deletePost: vi.fn().mockResolvedValue(undefined),
}))
vi.mock("@/services/scheduled-posts", () => ({
  listPostRows: vi.fn().mockResolvedValue([]),
  cancelScheduledPost: vi.fn().mockResolvedValue({ outcome: "cancelled" }),
  updateScheduledPost: vi.fn().mockResolvedValue({}),
  deleteScheduledPost: vi.fn().mockResolvedValue(undefined),
}))
vi.mock("@/services/platformDeletions", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/platformDeletions")>()),
  getPlatformDeletions: vi.fn(async () => []),
}))

// The failure strip reads one shared module-level cache; seed it per test so a
// group from one case cannot leak into the next.
beforeEach(() => resetPostFailureGroups([]))

const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
const bob = makeXConnector({ id: "conn-b", platform_username: "bob" })

function renderCard(
  post: Post,
  currentStatus: PostStatus,
  scheduledPosts?: ScheduledPost[],
  connectors: ConnectorResponse[] = [alice, bob],
) {
  const onPostChange = vi.fn()
  const tab: ListTab = post.publishedAt ? "published" : currentStatus
  const result = renderWithProviders(
    <PostCard
      post={post}
      currentStatus={currentStatus}
      onPostChange={onPostChange}
      connectors={connectors}
      scheduledPosts={scheduledPosts}
      vocabulary={listCardVocabulary(post, scheduledPosts, connectors, tab)}
    />,
  )
  return { ...result, onPostChange }
}

// A one-account card reads as its network's post (owner 11-24), any other as our own card.
const body = () => screen.queryByTestId("network-post-card") ?? screen.getByTestId("post-body")
/** A move from the card's "⋯". */
const pick = async (name: string) => {
  await userEvent.click(screen.getByTestId("post-card-menu"))
  await userEvent.click(await screen.findByRole("menuitem", { name }))
}
const openMenu = async () => {
  await userEvent.click(screen.getByTestId("post-card-menu"))
  await screen.findByTestId("post-card-menu-content")
}
// The header names a multi-account post: "2 channels" with its accounts' faces, else "Multi-channel post".
const multiLabels = () => screen.queryAllByText(/^(Multi-channel post|2 channels)$/)

describe("delivery identity on the Scheduled tab", () => {
  test("a cancelled sibling row no longer makes a one-account post read as multi-account", () => {
    const post = makePost({ id: "p1", status: "scheduled" })
    renderCard(post, "scheduled", [
      makeScheduledPost({ postId: post.id, socialConnectionId: alice.id, status: "pending" }),
      cancelledScheduledPost({ postId: post.id, socialConnectionId: bob.id }),
    ])
    expect(multiLabels()).toHaveLength(0)
    // Back to a single-delivery card: it reads as that network's post.
    expect(screen.getByTestId("network-post-card")).toBeInTheDocument()
  })

  test("two live rows still read as a multi-account post", () => {
    const post = makePost({ id: "p1", status: "scheduled" })
    renderCard(post, "scheduled", [
      makeScheduledPost({ postId: post.id, socialConnectionId: alice.id, status: "pending" }),
      makeScheduledPost({ postId: post.id, socialConnectionId: bob.id, status: "pending" }),
    ])
    expect(multiLabels().length).toBeGreaterThan(0)
    expect(screen.queryByTestId("network-post-card")).not.toBeInTheDocument()
  })
})

test("a Discord server's card is headed by the server's name, never the signed-in user's", () => {
  const server = makeConnector({ id: "conn-d", platform: "discord", platform_username: "", platform_display_name: "Tea Club" })
  const post = makePost({ id: "p1", status: "draft", socialConnectionId: server.id, socialConnectionUsername: "", socialConnectionPlatform: "discord" })
  renderCard(post, "draft", undefined, [server])
  expect(screen.getAllByText("Tea Club").length).toBeGreaterThan(0)
  expect(screen.queryByText("Tester")).not.toBeInTheDocument()
})

describe("a draft an AI app made for several accounts", () => {
  test("its target markers make it read as a multi-account post", () => {
    const post = makePost({
      id: "p1",
      status: "draft",
      socialConnectionId: alice.id,
      perConnectionSettings: { [bob.id]: { target: true } },
    })
    renderCard(post, "draft")
    expect(multiLabels().length).toBeGreaterThan(0)
    expect(screen.queryByTestId("network-post-card")).not.toBeInTheDocument()
  })

  test("a marker on a disconnected account leaves a one-account draft as it was", () => {
    const post = makePost({
      id: "p1",
      status: "draft",
      socialConnectionId: alice.id,
      perConnectionSettings: { "conn-gone": { target: true } },
    })
    renderCard(post, "draft")
    expect(multiLabels()).toHaveLength(0)
  })
})

describe("the text a single-delivery card shows", () => {
  test("a one-part version override is what the card shows", () => {
    const post = makePost({
      id: "p1",
      status: "scheduled",
      content: "the original",
      perConnectionSettings: { [alice.id]: { partsOverride: ["alice's version"] } },
    })
    renderCard(post, "scheduled", [
      makeScheduledPost({ postId: post.id, socialConnectionId: alice.id, status: "pending" }),
    ])
    expect(body()).toHaveTextContent("alice's version")
    expect(body()).not.toHaveTextContent("the original")
  })

  test("so is a text override", () => {
    const post = makePost({
      id: "p1",
      status: "scheduled",
      content: "the original",
      perConnectionSettings: { [alice.id]: { contentOverride: "alice text" } },
    })
    renderCard(post, "scheduled", [
      makeScheduledPost({ postId: post.id, socialConnectionId: alice.id, status: "pending" }),
    ])
    expect(body()).toHaveTextContent("alice text")
    expect(body()).not.toHaveTextContent("the original")
  })
})

describe("a draft carrying versions nobody can see", () => {
  test("names the accounts it stores a version for", () => {
    const post = makePost({
      id: "p1",
      status: "draft",
      perConnectionSettings: {
        [alice.id]: { contentOverride: "for alice" },
        [bob.id]: { partsOverride: ["for bob"] },
      },
    })
    renderCard(post, "draft")
    expect(screen.getByText("Versions for @alice, @bob")).toBeInTheDocument()
  })

  test("a plain draft gets no banner", () => {
    renderCard(makePost({ id: "p1", status: "draft" }), "draft")
    expect(screen.queryByText(/^Versions for/)).not.toBeInTheDocument()
  })
})

describe("archived cards are a record, not an editor", () => {
  test("the body is read-only", () => {
    const post = makePost({
      id: "p1",
      status: "archived",
      content: "what went out",
      deliveredConnectionIds: [alice.id],
    })
    renderCard(post, "archived")
    expect(screen.getByTestId("network-post-card")).toHaveTextContent("what went out")
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument()
  })

  test("delete asks first, then deletes", async () => {
    const post = makePost({ id: "p1", status: "archived", deliveredConnectionIds: [alice.id] })
    renderCard(post, "archived")
    await userEvent.click(screen.getByRole("button", { name: "Delete permanently" }))
    expect(deletePost).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole("button", { name: "Delete" }))
    // An Archive card (no publishedAt): the server spares a post that went out.
    expect(deletePost).toHaveBeenCalledWith("p1", { undeliveredOnly: true })
  })
})

// The calendar card's "Cancel schedule": read every row of
// the post, say what stops and where it lands, send the ids it showed.
describe("Cancel schedule", () => {
  /** The rows both the card and the server read hold. */
  function scheduled(rows: ScheduledPost[]) {
    const post = makePost({ id: "p1", status: "scheduled" })
    vi.mocked(listPostRows).mockResolvedValue(rows)
    vi.mocked(unschedulePost).mockResolvedValue(makePost({ id: "p1", status: "draft" }))
    renderCard(post, "scheduled", rows)
    return post
  }
  beforeEach(() => vi.mocked(unschedulePost).mockClear())

  test("asks first, naming the channels, then sends the rows it showed", async () => {
    const a = makeScheduledPost({ id: "sp-a", postId: "p1", socialConnectionId: alice.id, status: "pending" })
    const b = makeScheduledPost({ id: "sp-b", postId: "p1", socialConnectionId: bob.id, status: "pending", socialConnectionPlatform: "threads" })
    scheduled([a, b])
    await pick("Cancel schedule")
    const dialog = await screen.findByRole("alertdialog")
    expect(within(dialog).getByText("Cancel this post's schedule?")).toBeInTheDocument()
    expect(dialog).toHaveTextContent("It won't go out on X and Threads.")
    expect(unschedulePost).not.toHaveBeenCalled()
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel schedule" }))
    expect(unschedulePost).toHaveBeenCalledWith("p1", ["sp-a", "sp-b"])
  })

  test("Keep scheduled changes nothing", async () => {
    scheduled([makeScheduledPost({ postId: "p1", socialConnectionId: alice.id, status: "pending" })])
    await pick("Cancel schedule")
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Keep scheduled" }))
    expect(unschedulePost).not.toHaveBeenCalled()
  })

  test("a post that already went out says it lands in Archive", async () => {
    scheduled([
      publishedScheduledPost({ postId: "p1", socialConnectionId: alice.id }),
      makeScheduledPost({ postId: "p1", socialConnectionId: bob.id, status: "pending" }),
    ])
    await pick("Cancel schedule")
    expect(await screen.findByText("Part of this post already went out")).toBeInTheDocument()
    expect(screen.getByText(/moves to Archive/)).toBeInTheDocument()
  })

  test("nothing still going out: Move to Drafts goes without asking", async () => {
    const row = makeScheduledPost({ id: "sp-c", postId: "p1", socialConnectionId: alice.id, status: "cancelled" })
    scheduled([row])
    await pick("Move to Drafts")
    await vi.waitFor(() => expect(unschedulePost).toHaveBeenCalledWith("p1", ["sp-c"]))
    expect(screen.queryByRole("alertdialog")).toBeNull()
  })
})

describe("the Scheduled tab's trash (Move to Archive)", () => {
  beforeEach(() => vi.mocked(updatePostStatus).mockClear())

  test("a post whose only delivery was cancelled leaves in one click", async () => {
    const post = makePost({ id: "p1", status: "scheduled" })
    const { onPostChange } = renderCard(post, "scheduled", [
      cancelledScheduledPost({ postId: post.id, socialConnectionId: alice.id }),
    ])
    await userEvent.click(screen.getByRole("button", { name: "Move to Archive" }))
    expect(updatePostStatus).toHaveBeenCalledWith("p1", "archived")
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument()
    expect(onPostChange).toHaveBeenCalled()
  })

  test("a delivery that could still fire is named and cancelled with the archive", async () => {
    const post = makePost({ id: "p1", status: "scheduled" })
    renderCard(post, "scheduled", [
      makeScheduledPost({ postId: post.id, socialConnectionId: alice.id, status: "pending" }),
    ])
    await userEvent.click(screen.getByRole("button", { name: "Move to Archive" }))
    expect(updatePostStatus).not.toHaveBeenCalled()
    const dialog = screen.getByRole("alertdialog")
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel deliveries & archive" }))
    expect(updatePostStatus).toHaveBeenCalledWith("p1", "archived")
  })
})

describe("a card locked to one account's own thread parts", () => {
  test("says whose copy it is and offers the way in", () => {
    // Without this line nothing says the thread shown is not the post's own.
    const post = makeThreadPost([{ content: "one" }, { content: "two" }], {
      id: "p1",
      status: "draft",
      deliveredConnectionIds: [alice.id],
      perConnectionSettings: { [alice.id]: { partsOverride: ["alice one", "alice two"] } },
    })
    renderCard(post, "draft")
    expect(screen.getByText("Versions for @alice")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /Edit versions/ })).toBeInTheDocument()
  })
})


describe("an archived post that only half went out", () => {
  const failureGroup = {
    post_id: "p1",
    post_status: "archived",
    tasks: [
      {
        task_id: "t1",
        status: "failed" as const,
        platform: "x",
        platform_username: "bob",
        connection_id: bob.id,
        publish_task_id: "pt1",
        error: "Duplicate content",
      },
    ],
  }

  test("keeps the miss on the card, with a retry", () => {
    resetPostFailureGroups([failureGroup])
    renderCard(
      makePost({ id: "p1", status: "archived", deliveredConnectionIds: [alice.id] }),
      "archived",
    )
    expect(screen.getByText("Didn’t reach @bob")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument()
  })

  test("a draft with the same open failure keeps its own chips instead", () => {
    resetPostFailureGroups([failureGroup])
    renderCard(makePost({ id: "p1", status: "draft" }), "draft")
    expect(screen.queryByText("Didn’t reach @bob")).not.toBeInTheDocument()
  })
})

/**
 * A draft an AI app wrote as a REPLY to a reply the user received on X. The copy
 * alone reads as a stand-alone post, so the card has to say whom it answers
 * before the user publishes or schedules it. There is no web way to set or edit
 * the target — this is display only.
 */
describe("a reply draft says whom it answers", () => {
  test("names the handle and links to the reply on X, above the copy", () => {
    renderCard(
      makePost({
        id: "p1",
        status: "draft",
        content: "Thanks! The scheduler does the heavy lifting",
        replyTo: {
          id: "1949000000000000001",
          url: "https://x.com/someone/status/1949000000000000001",
          author: "someone",
          text: "How are you getting that much reach without ads?",
        },
      }),
      "draft",
    )

    const line = screen.getByTestId("reply-target-line")
    expect(line).toHaveTextContent("Replying to @someone")
    expect(line).toHaveTextContent("How are you getting that much reach without ads?")
    expect(within(line).getByRole("link", { name: "View on X" })).toHaveAttribute(
      "href",
      "https://x.com/someone/status/1949000000000000001",
    )
  })

  test("an ordinary draft renders no reply line at all", () => {
    renderCard(makePost({ id: "p1", status: "draft" }), "draft")
    expect(screen.queryByTestId("reply-target-line")).not.toBeInTheDocument()
  })
})

describe("a Published tab card (publishedAt set)", () => {
  const wentOut = "2026-08-19T09:30:00Z"

  test("an archived post that went out offers no Back to Draft, and its footer says its date is the created one", async () => {
    const post = makePost({ id: "p1", status: "archived", createdAt: "2026-08-14T08:00:00Z", publishedAt: wentOut })
    renderCard(post, "archived")

    await openMenu()
    expect(screen.queryByRole("menuitem", { name: "Back to Draft" })).toBeNull()
    const created = screen.getByText((_, el) => el?.tagName === "TIME" && el.getAttribute("dateTime") === "2026-08-14T08:00:00Z")
    expect(created.parentElement).toHaveTextContent(/Created\s/)
  })

  test("lists each copy that went out once, in the Published strip, not again as a schedule chip", () => {
    const row = publishedScheduledPost({ id: "sp1", postId: "p4", socialConnectionId: "conn-a" })
    const post = makePost({
      id: "p4", status: "archived", publishedAt: wentOut,
      publishedDeliveries: [{
        kind: "scheduled", id: "sp1", socialConnectionId: "conn-a", platform: "x", username: "alice", avatarUrl: null,
        publishedAt: wentOut, platformPostUrl: "https://x.com/alice/status/9", createdVia: null, clientKind: null,
        clientLabel: null,
      }],
    })
    renderCard(post, "archived", [row])

    const strip = screen.getByTestId("published-deliveries")
    expect(within(strip).getByTestId("published-delivery-link")).toHaveAttribute("href", "https://x.com/alice/status/9")
    expect(within(strip).getByTestId("published-delivery-via")).toHaveTextContent("Via scheduler")
    expect(screen.getAllByTestId("published-delivery")).toHaveLength(1)
    expect(screen.queryByRole("button", { name: /posted/i })).toBeNull()
  })

  test("a post still due elsewhere offers no Cancel schedule once one delivery went out", async () => {
    renderCard(makePost({ id: "p2", status: "scheduled", publishedAt: wentOut }), "scheduled")

    await openMenu()
    expect(screen.queryByRole("menuitem", { name: "Move to Drafts" })).toBeNull()
    expect(screen.queryByRole("menuitem", { name: "Cancel schedule" })).toBeNull()
  })

  test("off the Published tab an archived post keeps Back to Draft and its added date", async () => {
    const post = makePost({ id: "p3", status: "archived", createdAt: "2026-08-14T08:00:00Z" })
    const { container } = renderCard(post, "archived")

    await openMenu()
    expect(screen.getByRole("menuitem", { name: "Back to Draft" })).toBeInTheDocument()
    expect(container.querySelector("time")?.getAttribute("dateTime")).toBe("2026-08-14T08:00:00Z")
    expect(container.querySelector("time")?.parentElement).not.toHaveTextContent(/Created\s/)
    expect(screen.queryByTestId("published-deliveries")).toBeNull()
  })
})
