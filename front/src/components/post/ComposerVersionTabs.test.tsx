/**
 * An edit under "All channels" doesn't reach a channel with its own text: the
 * All tab says which channels it misses, and offers the same Update / Keep mine
 * as that channel's own tab (a YouTube own version went out old
 * while the user typed under All channels and saw nothing).
 */
import { describe, expect, test, vi } from "vitest"

import { makeConnector } from "@/test/factories/connectors"
import { renderWithProviders, screen, userEvent } from "@/test/render"
import type { ComposerView } from "@/components/post/composerContext"

import { ComposerVersionTabs } from "./ComposerVersionTabs"

const yt = makeConnector({ id: "yt", platform: "youtube", platform_username: "tube" })
const x = makeConnector({ id: "x", platform: "x", platform_username: "bird" })
const th = makeConnector({ id: "th", platform: "threads", platform_username: "loom" })

function renderTabs(over: { active?: string; versioned?: string[]; stale?: string[]; connectors?: typeof yt[] } = {}) {
  const c = {
    variantConnectors: over.connectors ?? [yt, x, th],
    activeCopyTarget: over.active ?? "shared",
    setActiveCopyTarget: vi.fn(),
    setSharedCopyPinned: vi.fn(),
    versionedCopyIds: new Set(over.versioned ?? over.stale ?? []),
    staleVersionIds: new Set(over.stale ?? []),
    invalidPublishTargetIds: [],
    scheduleTargetErrors: {},
    customizeFor: vi.fn(),
    revertToShared: vi.fn(),
    refreshVersionFromShared: vi.fn(),
    keepVersion: vi.fn(),
    assistantBusy: false,
    aiVersionIds: new Set<string>(),
  }
  renderWithProviders(<ComposerVersionTabs c={c as unknown as ComposerView} />)
  return c
}

describe("ComposerVersionTabs — All channels names the own versions an edit misses", () => {
  test("one stale channel: named, and Update refreshes it", async () => {
    const user = userEvent.setup()
    const c = renderTabs({ stale: ["yt"] })
    const line = screen.getByTestId("composer-version-stale-all")
    expect(line).toHaveTextContent("@tube keeps its own text, so this change isn't there.")
    await user.click(screen.getByTestId("composer-version-stale-all-update"))
    expect(c.refreshVersionFromShared).toHaveBeenCalledExactlyOnceWith("yt")
    expect(c.keepVersion).not.toHaveBeenCalled()
  })

  test("two stale channels: both named, Keep mine keeps each", async () => {
    const user = userEvent.setup()
    const c = renderTabs({ stale: ["yt", "th"] })
    expect(screen.getByTestId("composer-version-stale-all"))
      .toHaveTextContent("@tube, @loom keep their own text, so this change isn't there.")
    await user.click(screen.getByTestId("composer-version-stale-all-keep"))
    expect(c.keepVersion.mock.calls).toEqual([["yt"], ["th"]])
    expect(c.refreshVersionFromShared).not.toHaveBeenCalled()
  })

  test("a handle opens that channel's tab", async () => {
    const user = userEvent.setup()
    const c = renderTabs({ stale: ["yt"] })
    await user.click(screen.getByTestId("composer-version-stale-handle"))
    expect(c.setActiveCopyTarget).toHaveBeenCalledWith("yt")
  })

  test("no line without a stale own version: none, or own but in step", () => {
    renderTabs()
    expect(screen.queryByTestId("composer-version-stale-all")).not.toBeInTheDocument()
  })

  test("an own version still in step with the shared text: no line", () => {
    renderTabs({ versioned: ["yt"], stale: [] })
    expect(screen.queryByTestId("composer-version-stale-all")).not.toBeInTheDocument()
  })

  test("on the channel's own tab only its own line shows, not the All one", () => {
    renderTabs({ active: "yt", stale: ["yt"] })
    expect(screen.queryByTestId("composer-version-stale-all")).not.toBeInTheDocument()
    expect(screen.getByTestId("composer-version-stale")).toBeInTheDocument()
  })

  test("a stale channel's tab mark says the shared text changed", () => {
    renderTabs({ versioned: ["yt", "x"], stale: ["yt"] })
    expect(screen.getByLabelText("Custom text — shared text changed")).toBeInTheDocument()
    expect(screen.getByLabelText("Custom text")).toBeInTheDocument()
  })
})
