import { act, renderHook } from "@testing-library/react"
import { describe, expect, test, vi } from "vitest"
import { makeConnector } from "@/test/factories/connectors"
import type { ComposerStateStage } from "@/components/post/composerContext"
import { useComposerPlatformSettings } from "./useComposerPlatformSettings"

const x = makeConnector({ id: "x", platform: "x", platform_username: "alice" })
const mastodon = makeConnector({ id: "toot", platform: "mastodon", platform_username: "bob" })

function render(extra: Record<string, unknown>) {
  const ctx = {
    connectors: [x, mastodon],
    newPostConnectionId: "x",
    setHasPendingEdits: vi.fn(),
    planResolved: true,
    selectedScheduleAccounts: new Set(["x", "toot"]),
    selectedPublishAccounts: new Set<string>(),
    heldPostAccounts: new Set<string>(),
    ...extra,
  } as unknown as ComposerStateStage
  return renderHook((props: Partial<ComposerStateStage>) => useComposerPlatformSettings({ ...ctx, ...props }), {
    initialProps: {},
  })
}

describe("useComposerPlatformSettings: what a save sends", () => {
  test("A channel unticked after its settings were edited sends none; ticked again, they come back", () => {
    const view = render({})
    act(() => view.result.current.patchConnectionPlatformSettings("toot", { networkSettings: { spoiler_text: "cw" } }))
    expect(view.result.current.connectionPlatformSettingsPayload.toot).toEqual({ networkSettings: { spoiler_text: "cw" } })

    view.rerender({ selectedScheduleAccounts: new Set(["x"]) })
    expect(view.result.current.connectionPlatformSettingsPayload).not.toHaveProperty("toot")
    expect(view.result.current.connectionPlatformSettingsPayload).toHaveProperty("x")

    view.rerender({ selectedScheduleAccounts: new Set(["x", "toot"]) })
    expect(view.result.current.connectionPlatformSettingsPayload.toot).toEqual({ networkSettings: { spoiler_text: "cw" } })
  })

  test("before the post's rows are read, every edited account still sends its settings", () => {
    const view = render({ planResolved: false, selectedScheduleAccounts: new Set<string>() })
    act(() => view.result.current.patchConnectionPlatformSettings("toot", { networkSettings: { spoiler_text: "cw" } }))
    expect(view.result.current.connectionPlatformSettingsPayload).toHaveProperty("toot")
  })
})
