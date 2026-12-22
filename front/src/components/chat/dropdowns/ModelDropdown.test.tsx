import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { IntlProvider } from "react-intl"
import { describe, expect, it, vi } from "vitest"

import enMessages from "@/locales/en.json"
import { IsMobileOverrideProvider } from "@/hooks/useIsMobile"
import { aiModelItem } from "@/test/factories/reference"

import { ModelDropdown } from "./ModelDropdown"

// A model chosen here is the user's pick — the composer's
// pre-selected default is not — so the choice carries `picked: true`.
describe("ModelDropdown", () => {
  it("hands up a chosen model as the user's pick", async () => {
    const onSelectModel = vi.fn()
    const models = [
      aiModelItem({ id: 1, slug: "sonnet", name: "Claude Sonnet 5.6", order: 1 }),
      aiModelItem({ id: 2, slug: "opus", name: "Claude Opus 5", order: 2 }),
    ]
    render(
      <IntlProvider locale="en" defaultLocale="en" messages={enMessages as Record<string, string>}>
        <IsMobileOverrideProvider value={false}>
          <ModelDropdown models={models} selectedModel={{ slug: "sonnet", name: "Claude Sonnet 5.6" }} onSelectModel={onSelectModel} />
        </IsMobileOverrideProvider>
      </IntlProvider>,
    )

    await userEvent.click(screen.getByRole("button", { name: /Claude Sonnet 5.6/ }))
    await userEvent.click(await screen.findByText("Claude Opus 5"))

    expect(onSelectModel).toHaveBeenCalledWith({ slug: "opus", name: "Claude Opus 5", picked: true })
  })
})
