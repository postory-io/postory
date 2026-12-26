/**
 * The Publish now? confirm labels each account by whether it sends its own
 * version. A version stored only as parts (a thread, or a Studio card's
 * per-account parts_override) is still that account's own copy: QA saw a
 * Studio X+Bluesky card, X unticked, list Bluesky as "Shared text" while its
 * own text was what went out.
 */
import { render, screen } from "@testing-library/react"
import { IntlProvider } from "react-intl"
import { describe, expect, it, vi } from "vitest"

import enMessages from "@/locales/en.json"
import { makeBlueskyConnector, makeScheduledPost, makeXConnector } from "@/test/factories"

import { ComposerConfirmDialogs } from "./ComposerConfirmDialogs"
import type { ComposerView } from "./composerContext"
import { DEFAULT_PLATFORM_SETTINGS } from "./useComposerPlatformSettings"

function view(over: Partial<ComposerView>): ComposerView {
  return {
    connectors: [],
    isPublishConfirmOpen: true,
    setIsPublishConfirmOpen: vi.fn(),
    selectedPublishAccounts: new Set<string>(),
    selectedScheduleAccounts: new Set<string>(),
    contentOverrides: {},
    partsOverrides: {},
    versionedCopyIds: new Set<string>(),
    schedules: {},
    existingRows: [],
    hasMixedDelivery: false,
    composerScheduleMode: "auto",
    primaryButton: { label: "Publish now" },
    isBusy: false,
    cancelPublishConfirm: vi.fn(),
    handleConfirmDelivery: vi.fn(),
    channelGoesAgain: () => false,
    settingsForConnection: () => DEFAULT_PLATFORM_SETTINGS,
    conflictingScheduleRows: [],
    cancelSchedule: { impact: null, busy: false, start: vi.fn(), confirm: vi.fn(), close: vi.fn() },
    // The X root-link price: no root link here, price not loaded.
    effectivePartsFor: () => [],
    newPostContent: "",
    xLinkPrice: {
      price: null, failed: false, retry: vi.fn(), eligibleIds: [], eligibleCount: 0, targetCount: 0,
      acknowledge: vi.fn(), guard: () => false, needsAcknowledgement: () => false,
    },
    ...over,
  } as unknown as ComposerView
}

const renderDialogs = (c: ComposerView) =>
  render(<IntlProvider locale="en" messages={enMessages}><ComposerConfirmDialogs c={c} /></IntlProvider>)

describe("Publish now? copy label", () => {
  const x = makeXConnector({ id: "x1", platform_username: "xuser" })
  const bsky = makeBlueskyConnector({ id: "b1", platform_username: "buser.bsky.social" })

  it("an account whose version lives only in parts reads Customized", () => {
    renderDialogs(view({
      connectors: [x, bsky],
      selectedPublishAccounts: new Set(["b1"]),
      contentOverrides: {},
      partsOverrides: { b1: [{ content: "— written for Bluesky", mediaIds: [] }] },
      versionedCopyIds: new Set(["b1"]),
    }))
    expect(screen.getByText("Customized")).toBeInTheDocument()
    expect(screen.queryByText("Shared text")).not.toBeInTheDocument()
  })

  it("an account with no version of its own reads Shared text", () => {
    renderDialogs(view({
      connectors: [x, bsky],
      selectedPublishAccounts: new Set(["x1", "b1"]),
      contentOverrides: { b1: "own text" },
      versionedCopyIds: new Set(["b1"]),
    }))
    expect(screen.getByText("Shared text")).toBeInTheDocument()
    expect(screen.getByText("Customized")).toBeInTheDocument()
  })
})

// Archiving throws away what was typed since the last save, and neither confirm said so.
describe("archiving over unsaved edits", () => {
  const LOST = /Your unsaved edits will be lost\./
  const LOST_IF_ARCHIVED = /If the post is archived, your unsaved edits will be lost\./
  const rows = (...list: ReturnType<typeof makeScheduledPost>[]) =>
    Object.fromEntries(list.map((row) => [row.socialConnectionId, row]))
  const archiveView = (over: Partial<ComposerView>) => view({
    isPublishConfirmOpen: false, existingRows: {}, setIsArchiveConfirmOpen: vi.fn(), setShowArchiveWarning: vi.fn(),
    hasPendingEdits: true, ...over,
  })
  const said = () => screen.getByRole("alertdialog").textContent ?? ""

  it("Move to archive? says the edits go, and only when there are any", () => {
    const { unmount } = renderDialogs(archiveView({ isArchiveConfirmOpen: true }))
    expect(said()).toMatch(/restore it later from the Archive tab\. Your unsaved edits will be lost\./)
    unmount()
    renderDialogs(archiveView({ isArchiveConfirmOpen: true, hasPendingEdits: false }))
    expect(said()).not.toMatch(/unsaved edits/)
  })

  it("Archive scheduled post? says it too, and only when there are any", () => {
    const existingRows = rows(makeScheduledPost({ status: "pending" }))
    const { unmount } = renderDialogs(archiveView({ showArchiveWarning: true, existingRows }))
    expect(said()).toMatch(LOST)
    expect(said()).not.toMatch(LOST_IF_ARCHIVED)
    unmount()
    renderDialogs(archiveView({ showArchiveWarning: true, existingRows, hasPendingEdits: false }))
    expect(said()).not.toMatch(/unsaved edits/)
  })

  // Waiting for a retry it is cancelled at once, and the post is archived; really on its way out it may keep the
  // post, and the composer with its edits, open. Both read `publishing`, so the note holds for either.
  it.each([
    ["waits for a retry", { retryCount: 1, nextRetryAt: "2099-01-01T10:00:00Z" }],
    ["is really on its way out", {}],
  ])("with a delivery that %s the note says when the edits go", (_, over) => {
    renderDialogs(archiveView({
      showArchiveWarning: true,
      existingRows: rows(makeScheduledPost({ status: "publishing", ...over })),
    }))
    expect(said()).toMatch(LOST_IF_ARCHIVED)
  })
})
