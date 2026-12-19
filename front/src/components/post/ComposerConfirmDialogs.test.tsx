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
import { makeBlueskyConnector, makeXConnector } from "@/test/factories"

import { ComposerConfirmDialogs } from "./ComposerConfirmDialogs"
import type { ComposerView } from "./composerContext"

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
