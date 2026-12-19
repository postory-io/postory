import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"
import { IntlWrapper } from "@/test/render/providers"

import { MultiAccountCopyBanner } from "./MultiAccountPostContext"

function banner(accountCount: number, customizedCount: number) {
  render(<IntlWrapper><MultiAccountCopyBanner accountCount={accountCount} customizedCount={customizedCount} /></IntlWrapper>)
}

describe("the Drafts card's shared-copy line", () => {
  it("says each account has its own version when none uses the shared copy", () => {
    banner(2, 2)
    expect(screen.getByText("Each channel has its own version")).toBeInTheDocument()
    expect(screen.queryByText(/Used by 0/)).toBeNull()
  })

  it("counts the accounts on the shared copy when some do", () => {
    banner(3, 1)
    expect(screen.getByText("Used by 2 of 3 channels · 1 customized")).toBeInTheDocument()
  })

  it("says every account uses it when none is customized", () => {
    banner(2, 0)
    expect(screen.getByText("Used by all 2 channels")).toBeInTheDocument()
  })
})
