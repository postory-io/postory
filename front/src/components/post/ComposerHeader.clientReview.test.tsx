/**
 * Request approval only where the server takes one: a draft or scheduled post.
 * A published (archived) post offered it and every click was a 409.
 */
import { describe, expect, it, vi } from "vitest"
import { renderWithProviders as render, screen } from "@/test/render"
import { Dialog } from "@/components/ui/dialog"
import type { ComposerView } from "@/components/post/composerContext"
import type { Post, PostStatus } from "@/types/post"
import { ComposerHeader } from "./ComposerHeader"

vi.mock("@/components/review/ClientReviewButton", () => ({
  ClientReviewButton: () => <button data-testid="client-review-trigger">Request approval</button>,
}))
vi.mock("@/components/share/SharePreviewButton", () => ({
  SharePreviewButton: () => <button data-testid="share-preview-trigger">Share preview</button>,
}))

function renderHeader(status: PostStatus) {
  const c = {
    isEditMode: true,
    isBusy: false,
    handleCancelCreate: vi.fn(),
    draftPostId: "p1",
    sessionId: undefined,
    hasPendingEdits: false,
    onPickExistingPost: undefined,
    handlePickExistingPost: vi.fn(),
    phoneView: "editor",
    setPhoneView: vi.fn(),
    initialPost: { id: "p1", status } as Post,
  } as unknown as ComposerView
  return render(
    <Dialog open>
      <ComposerHeader c={c} openInChat={{ start: vi.fn(), blockedReason: null }} />
    </Dialog>,
  )
}

describe("ComposerHeader Request approval", () => {
  it.each<PostStatus>(["draft", "scheduled"])("shows it on a %s post", (status) => {
    renderHeader(status)
    expect(screen.getByTestId("client-review-trigger")).toBeInTheDocument()
  })

  it("hides it on an archived (published) post, Share preview stays", () => {
    renderHeader("archived")
    expect(screen.queryByTestId("client-review-trigger")).not.toBeInTheDocument()
    expect(screen.getByTestId("share-preview-trigger")).toBeInTheDocument()
  })
})
