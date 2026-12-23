/**
 * The composer a post card opens survives a change that drops the card from
 * its list.
 *
 * On the posts list the composer is drawn inside the card — opened from the card's
 * edit (`PostCardDialogs`) or from a delivery chip (`ScheduleIndicator`).
 * Cancelling an AI app's approved send (or a Remove of the last row) takes the
 * post back to Drafts, and refreshing the Scheduled tab at once removed the
 * card — and the open composer with it, unsaved edits included. Both hosts now
 * hold the composer's refresh until it closes.
 */
import { useState } from "react"
import { describe, expect, test, vi } from "vitest"

import { act, renderWithProviders, screen } from "@/test/render"
import { makePost, makeScheduledPost, makeXConnector } from "@/test/factories"
import type { PostCardActions } from "@/components/post/usePostCardActions"
import type { Post } from "@/types/post"

import { PostCardDialogs } from "./PostCardDialogs"
import { ScheduleIndicator } from "./ScheduleIndicator"

interface ComposerStubProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onPostCreated: (postId?: string) => void
  onScheduledChange?: () => void
}

// What the real composer does on each path: an approved cancel reports
// `onScheduledChange` and stays open (useComposerRowActions); a save closes and
// then reports `onPostCreated` (useComposerSave).
vi.mock("@/components/post/CreatePostModal", () => ({
  CreatePostModal: ({ open, onOpenChange, onPostCreated, onScheduledChange }: ComposerStubProps) =>
    open ? (
      <div data-testid="composer">
        <button onClick={() => onScheduledChange?.()}>approved cancel</button>
        <button onClick={() => onOpenChange(false)}>close</button>
        <button
          onClick={() => {
            onOpenChange(false)
            onPostCreated("p1")
          }}
        >
          save
        </button>
      </div>
    ) : null,
}))
vi.mock("@/components/post/CustomizeDrawer", () => ({ CustomizeDrawer: () => null }))
vi.mock("@/components/post/XLinkBlockedDialog", () => ({ XLinkBlockedDialog: () => null }))
vi.mock("@/components/post/PostToAccount", () => ({ PostToAccountDialog: () => null }))
vi.mock("@/components/post/ScheduleWarningDialogs", () => ({
  ArchiveScheduleWarning: () => null,
  PostNowScheduleWarning: () => null,
}))
vi.mock("@/components/post/PostDestructiveWarnings", () => ({
  DeletePostWarning: () => null,
}))
vi.mock("@/components/calendar/cards/useCancelSchedule", () => ({ CancelScheduleDialog: () => null }))

function Card({ post, onPostChange }: { post: Post; onPostChange: () => void }) {
  const [isScheduleOpen, setIsScheduleOpen] = useState(true)
  const actions: Partial<PostCardActions> = {
    activeSchedules: [],
    otherSchedules: [],
    confirmConnector: null,
    isScheduleOpen,
    setIsScheduleOpen,
  }
  return (
    <PostCardDialogs
      post={post}
      connectors={[]}
      effectiveConnectionId={null}
      onPostChange={onPostChange}
      actions={actions as PostCardActions}
      xLinkBlockOpen={false}
      setXLinkBlockOpen={() => {}}
      assistantCaller="drafts_modal"
    />
  )
}

const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })

/** A card on the Scheduled tab that opened its composer from a delivery chip. */
function ChipCard({ post, onPostChange }: { post: Post; onPostChange: () => void }) {
  const row = makeScheduledPost({ postId: post.id, socialConnectionId: alice.id })
  return (
    <ScheduleIndicator
      scheduledPosts={[row]}
      onUpdated={onPostChange}
      post={post}
      connectors={[alice]}
    />
  )
}

/** The Scheduled tab: a refresh re-reads the server, where the post is now a draft. */
function ScheduledTab({ refresh, host = "card" }: { refresh: () => void; host?: "card" | "chip" }) {
  const post = makePost({ id: "p1", status: "scheduled" })
  const [listed, setListed] = useState(true)
  const onPostChange = () => {
    refresh()
    setListed(false)
  }
  if (!listed) return <p>Nothing scheduled</p>
  return host === "card"
    ? <Card post={post} onPostChange={onPostChange} />
    : <ChipCard post={post} onPostChange={onPostChange} />
}

describe("a composer opened from a post card", () => {
  test("stays open after an approved cancel, and the list refreshes when it closes", async () => {
    const refresh = vi.fn()
    renderWithProviders(<ScheduledTab refresh={refresh} />)

    await act(async () => screen.getByText("approved cancel").click())

    expect(screen.getByTestId("composer")).toBeInTheDocument()
    expect(refresh).not.toHaveBeenCalled()

    await act(async () => screen.getByText("close").click())

    expect(refresh).toHaveBeenCalledTimes(1)
    expect(screen.queryByTestId("composer")).not.toBeInTheDocument()
    expect(screen.getByText("Nothing scheduled")).toBeInTheDocument()
  })

  test("closing with nothing changed refreshes nothing", async () => {
    const refresh = vi.fn()
    renderWithProviders(<ScheduledTab refresh={refresh} />)

    await act(async () => screen.getByText("close").click())

    expect(refresh).not.toHaveBeenCalled()
  })

  test("a save that closes first and then reports still refreshes, once", async () => {
    const refresh = vi.fn()
    renderWithProviders(<ScheduledTab refresh={refresh} />)

    await act(async () => screen.getByText("save").click())

    expect(refresh).toHaveBeenCalledTimes(1)
  })
})

describe("a composer opened from a delivery chip", () => {
  test("stays open after an approved cancel, and the list refreshes when it closes", async () => {
    const refresh = vi.fn()
    renderWithProviders(<ScheduledTab refresh={refresh} host="chip" />)

    await act(async () => screen.getByRole("button", { name: /Scheduled/ }).click())
    await act(async () => screen.getByText("approved cancel").click())

    expect(screen.getByTestId("composer")).toBeInTheDocument()
    expect(refresh).not.toHaveBeenCalled()

    await act(async () => screen.getByText("close").click())

    expect(refresh).toHaveBeenCalledTimes(1)
    expect(screen.getByText("Nothing scheduled")).toBeInTheDocument()
  })
})
