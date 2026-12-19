/** The composer's Connectors popover (elements left it for their own button):
 * a Plug icon at every width — what is on in its label and tooltip — opening one searched list. */
import { screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"

import { renderWith } from "@/test/render/providers"
import type { ToolConnection } from "@/services/toolConnectors"

import { ComposerContextPanel } from "./ComposerContextPanel"

const conn = (id: string, name: string, slug: string) => ({
  id, name, provider_slug: slug, chat_slug: slug, status: "connected", enabled: true, tools: [{ name: "search", policy: "always" }],
}) as unknown as ToolConnection
const panel = (overrides = {}) => ({
  available: true, connections: [] as ToolConnection[], isLoading: false, needsSettings: false,
  chosenIds: [] as string[], onToggle: vi.fn(), ...overrides,
})
const openPanel = async () => {
  const user = userEvent.setup()
  await user.click(screen.getByTestId("context-selector"))
  return { user, panel: await screen.findByTestId("context-panel") }
}

describe("ComposerContextPanel", () => {
  it("connectors only: a row names its @slug and a click toggles it and stays; search by name or slug", async () => {
    const onToggle = vi.fn()
    renderWith(
      <ComposerContextPanel toolConnectors={panel({ connections: [conn("c1", "Notion", "notion"), conn("c2", "Acme CRM", "acme-crm")], onToggle })} />,
      { referenceData: true },
    )
    expect(screen.getByTestId("context-selector")).toHaveAccessibleName("Connectors")
    const { user } = await openPanel()
    expect(screen.queryByRole("tab")).toBeNull()
    expect(screen.getByRole("checkbox", { name: /^Notion, @notion · 1 tool/ })).not.toBeChecked()
    await user.click(screen.getByRole("checkbox", { name: /^Notion/ }))
    expect(onToggle).toHaveBeenCalledWith("c1")
    expect(screen.getByTestId("context-panel")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Manage connectors" })).toHaveAttribute("href", "/settings/connectors")
    expect(screen.getByRole("link", { name: "Notion in Settings" })).toHaveAttribute("href", "/settings/connectors?tab=connected")
    await user.type(screen.getByRole("searchbox", { name: "Search connectors" }), "acme-")
    expect(screen.queryByRole("checkbox", { name: /^Notion/ })).toBeNull()
    expect(screen.getByRole("checkbox", { name: /^Acme CRM/ })).toBeInTheDocument()
  })

  it("one the message names: a dot and its count on the icon, its row checked, no accent colour", async () => {
    renderWith(<ComposerContextPanel toolConnectors={panel({ connections: [conn("c1", "Notion", "notion")], chosenIds: ["c1"] })} />, { referenceData: true })
    const trigger = screen.getByTestId("context-selector")
    expect(trigger).toHaveAccessibleName("Connectors: 1 on")
    expect(trigger).toHaveAttribute("data-chosen")
    expect(trigger.className).not.toContain("spot")
    await openPanel()
    expect(screen.getByRole("checkbox", { name: /^Notion/ })).toBeChecked()
  })

  it("none ready: Connect your first tool, or a pointer to Settings; a chat that cannot use them says so", async () => {
    const { unmount } = renderWith(<ComposerContextPanel toolConnectors={panel()} />, { referenceData: true })
    await openPanel()
    expect(screen.getByRole("link", { name: "Connect your first tool" })).toHaveAttribute("href", "/settings/connectors")
    unmount()
    const second = renderWith(<ComposerContextPanel toolConnectors={panel({ needsSettings: true })} />, { referenceData: true })
    expect((await openPanel()).panel).toHaveTextContent("Your connectors need a look in Settings first.")
    second.unmount()
    renderWith(<ComposerContextPanel toolConnectors={panel({ available: false, chosenIds: ["c1"] })} />, { referenceData: true })
    expect(screen.getByTestId("context-selector")).not.toHaveAttribute("data-chosen")
    expect((await openPanel()).panel).toHaveTextContent("Connectors aren’t available in this chat.")
  })

  it("a failed load says so and offers Retry", async () => {
    const onRetry = vi.fn()
    renderWith(<ComposerContextPanel toolConnectors={panel({ failed: true, onRetry })} />, { referenceData: true })
    const { user, panel: shown } = await openPanel()
    expect(shown).toHaveTextContent("Couldn’t load your connectors")
    await user.click(screen.getByTestId("connectors-retry"))
    expect(onRetry).toHaveBeenCalledOnce()
  })
})
