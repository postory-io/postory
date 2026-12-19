import { render, screen } from "@testing-library/react"
import { createIntl, IntlProvider } from "react-intl"
import { afterEach, describe, expect, it, vi } from "vitest"

import { videoGenerateLabel, VideoOfferMade } from "@/components/chat/cards/videoCardPrice"
import { videoModeHint } from "@/components/chat/videoMode/videoModeHint"
import { aiImageRegenerateLabel, AiImagePriceTag } from "@/components/media/aiImageCharge"
import { namesCredits } from "@/components/media/aiPriceText"
import en from "@/locales/en.json"

const edition = vi.hoisted(() => ({ sells: false }))
vi.mock("@/edition/sells", () => ({ get SELLS() { return edition.sells } }))

const intl = createIntl({ locale: "en", messages: en })
const inIntl = (node: React.ReactNode) => render(<IntlProvider locale="en" messages={en}>{node}</IntlProvider>)

// A self-hosted copy linked to Postory Cloud runs its AI through the cloud, which prices it above 0; the
// open edition names that price before a press and the charge after, and nothing at 0 (an unlinked copy, own keys).
describe("an AI price in the open edition", () => {
  afterEach(() => { edition.sells = false })

  it("names a price above 0", () => {
    expect(namesCredits(9)).toBe(true)
    expect(videoGenerateLabel(9, intl)).toBe("Generate · up to 9 credits")
    expect(aiImageRegenerateLabel(3, intl)).toBe("Regenerate · up to 3 credits")
    expect(videoModeHint("Seedance, 5 s", 9, intl)).toBe("Video settings: Seedance, 5 s · up to 9 credits")
    inIntl(<><AiImagePriceTag price={3} /><VideoOfferMade credits={9} /></>)
    expect(screen.getByText("up to 3 credits")).toBeInTheDocument()
    expect(screen.getByTestId("video-offer-made")).toHaveTextContent("Made · 9 credits charged")
  })

  it("names nothing at 0 or none", () => {
    expect(namesCredits(0)).toBe(false)
    expect(namesCredits(null)).toBe(false)
    expect(videoGenerateLabel(0, intl)).toBe("Generate")
    expect(aiImageRegenerateLabel(0, intl)).toBe("Regenerate")
    expect(videoModeHint("Seedance, 5 s", 0, intl)).toBe("Seedance, 5 s")
    const { container } = inIntl(<><AiImagePriceTag price={0} /><VideoOfferMade credits={0} /></>)
    expect(container).toBeEmptyDOMElement()
  })

  it("where the edition sells, names 0 too, as before", () => {
    edition.sells = true
    expect(namesCredits(null)).toBe(true)
    expect(aiImageRegenerateLabel(0, intl)).toBe("Regenerate · free (subscription)")
    inIntl(<VideoOfferMade credits={0} />)
    expect(screen.getByTestId("video-offer-made")).toHaveTextContent("Made · no credits charged")
  })
})
