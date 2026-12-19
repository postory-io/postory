import { fireEvent, render, screen } from "@testing-library/react"
import { IntlProvider } from "react-intl"
import { describe, expect, it, vi } from "vitest"

import { LocaleContext } from "@/components/i18n/useSiteText"
import enMessages from "@/locales/en.json"
import { IsMobileOverrideProvider } from "@/hooks/useIsMobile"

import { PostsDateFilter } from "./PostsDateFilter"
import { PostsEmptyState, PostsNoSearchResults } from "./PostsEmptyState"
import { PostsSearchBar } from "./PostsSearchBar"

// The words are English in every locale here: only the date formatting follows the locale.
function renderIn(locale: "en" | "de", ui: React.ReactElement) {
  return render(
    <IntlProvider locale={locale} defaultLocale="en" messages={enMessages as Record<string, string>} onError={(err) => { throw err }}>
      <LocaleContext.Provider value={locale}>
        <IsMobileOverrideProvider value={false}>{ui}</IsMobileOverrideProvider>
      </LocaleContext.Provider>
    </IntlProvider>,
  )
}

describe("PostsDateFilter locale", () => {
  it("reads as before in en", () => {
    renderIn("en", <PostsDateFilter from="2026-03-05" to="2026-03-09" onChange={vi.fn()} />)
    const trigger = screen.getByRole("button", { name: "Filter by date" })
    expect(trigger).toHaveTextContent("Mar 5 – Mar 9")
    expect(screen.getByRole("button", { name: "Clear date filter" })).toBeInTheDocument()
    fireEvent.click(trigger)
    expect(screen.getByRole("button", { name: "All time" })).toBeInTheDocument()
    expect(screen.getByText("March 2026")).toBeInTheDocument()
  })

  it("formats the range and the calendar month in the interface language", async () => {
    renderIn("de", <PostsDateFilter from="2026-03-05" to="2026-03-09" onChange={vi.fn()} />)
    const march = new Intl.DateTimeFormat("de", { month: "short" }).format(new Date(2026, 2, 5))
    const trigger = screen.getByRole("button", { name: "Filter by date" })
    expect(trigger.textContent).toContain(march)
    expect(trigger.textContent).not.toContain("Mar 5")
    fireEvent.click(trigger)
    expect(await screen.findByText(new Intl.DateTimeFormat("de", { month: "long", year: "numeric" }).format(new Date(2026, 2, 5)))).toBeInTheDocument()
    expect(screen.queryByText("March 2026")).not.toBeInTheDocument()
  })
})

describe("PostsSearchBar locale", () => {
  it("reads as before in en", () => {
    renderIn("en", <PostsSearchBar value="" onChange={vi.fn()} />)
    expect(screen.getByRole("textbox", { name: "Search posts" })).toHaveAttribute("placeholder", "Search posts...")
  })
})

describe("PostsEmptyState locale", () => {
  it("reads as before in en", () => {
    renderIn("en", <PostsEmptyState variant="draft" onCreatePost={vi.fn()} />)
    expect(screen.getByRole("heading", { name: "No drafts yet" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "New post" })).toBeInTheDocument()
  })

  it("renders the no-results query title", () => {
    renderIn("en", <PostsNoSearchResults query="cats" onClear={vi.fn()} />)
    expect(screen.getByRole("heading", { name: "No posts match “cats”" })).toBeInTheDocument()
  })
})
