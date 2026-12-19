import { screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"

import { renderWithProviders } from "@/test/render"
import { renderWith } from "@/test/render/providers"
import type { SessionPost } from "@/types/session"

import { HistorySheet, HistorySheetView } from "./HistorySheet"

const archivedPost: SessionPost = {
  id: "archived-1",
  post: "An archived post with a video",
  parts: null,
  isThread: false,
  createdAt: "2026-10-24T08:00:00Z",
  updatedAt: "2026-10-24T08:00:00Z",
  archivedAt: "2026-10-24T09:00:00Z",
  parentId: null,
  model: null,
  dbPostId: "shadow-1",
  topicTag: null,
  communityId: null,
  shareWithFollowers: true,
  isGhost: false,
  socialConnectionId: null,
}

describe("Post History permanent delete", () => {
  it("names the control and requires confirmation before deleting", async () => {
    const user = userEvent.setup()
    const onDelete = vi.fn()
    renderWithProviders(
      <HistorySheetView
        open
        onOpenChange={vi.fn()}
        archivedPosts={[archivedPost]}
        onRestore={vi.fn()}
        onDelete={onDelete}
      />,
    )

    const deleteButton = screen.getByRole("button", { name: "Delete archived post permanently" })
    await user.click(deleteButton)
    expect(screen.getByRole("alertdialog", { name: "Delete this version?" })).toBeInTheDocument()
    expect(onDelete).not.toHaveBeenCalled()

    await user.click(screen.getByRole("button", { name: "Cancel" }))
    expect(onDelete).not.toHaveBeenCalled()
    expect(screen.getByText(archivedPost.post)).toBeInTheDocument()

    await user.click(deleteButton)
    await user.click(screen.getByRole("button", { name: /^Delete$/ }))
    expect(onDelete).toHaveBeenCalledExactlyOnceWith(archivedPost.id)
  })

  // Another user's chat (an admin's read-only view) lists its history, never restores or deletes.
  it("offers no Restore or Delete without a restore handler", () => {
    renderWith(<HistorySheet open onOpenChange={vi.fn()} sessionId="s-1" archivedPosts={[archivedPost]} />, { referenceData: true })
    expect(screen.getByText(archivedPost.post)).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Restore" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Delete archived post permanently" })).toBeNull()
  })

  it("offers Restore and Delete to the owner", () => {
    renderWith(<HistorySheet open onOpenChange={vi.fn()} sessionId="s-1" archivedPosts={[archivedPost]} onRestoreComplete={vi.fn()} />, { referenceData: true })
    expect(screen.getByRole("button", { name: "Delete archived post permanently" })).toBeInTheDocument()
  })
})
