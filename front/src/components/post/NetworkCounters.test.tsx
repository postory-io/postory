import type { ReactElement } from "react"
import { IntlProvider } from "react-intl"
import { describe, expect, test } from "vitest"
import en from "@/locales/en.json"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { makeConnector } from "@/test/factories"
import { xTextLimits } from "@/test/factories/networks"
import { render, renderWithProviders, screen, within } from "@/test/render"
import { NetworkCounters, counterState } from "./NetworkCounters"
import { hintOf } from "@/test/support/hint"

const freeX = makeConnector({ platform: "x", platform_username: "free_x", subscription_type: "None", text_limits: xTextLimits("free") })
// Premium Basic: no checkmark, only the subscription tells it.
const basicX = makeConnector({ platform: "x", platform_username: "basic_x", subscription_type: "Basic", text_limits: xTextLimits("premium") })
const threads = makeConnector({ platform: "threads", platform_username: "th", text_limits: { limit: 500, publish_limit: 500, tier: null } })
const bluesky = makeConnector({ platform: "bluesky", platform_username: "sky", text_limits: { limit: 300, publish_limit: 300, tier: null } })

function counters() {
  return screen.getAllByTestId("network-counter").map((item) => [
    item.getAttribute("data-platform"),
    within(item).getByTestId("network-counter-value").textContent,
  ])
}

describe("NetworkCounters", () => {
  test("shows 280 for a free X account and 25,000 for Premium Basic, every network at once", () => {
    renderWithProviders(
      <NetworkCounters items={[freeX, basicX, threads, bluesky].map((connector) => ({ connector, parts: ["Hello"] }))} />,
    )
    expect(counters()).toEqual([
      ["x", "5 / 280"],
      ["x", "5 / 25,000"],
      ["threads", "5 / 500"],
      ["bluesky", "5 / 300"],
    ])
    expect(screen.getByRole("list", { name: "Characters per channel" })).toBeInTheDocument()
    expect(screen.getAllByTestId("network-counter")[0]).toHaveAccessibleName("@free_x: 5 of 280 characters")
    expect(screen.getAllByTestId("network-counter")[1]).toHaveAccessibleName("@basic_x: 5 of 25,000 characters")
  })

  test("a Premium X account's chip says why its limit is 25,000; a free one says nothing", () => {
    renderWithProviders(
      <NetworkCounters items={[freeX, basicX].map((connector) => ({ connector, parts: ["Hello"] }))} />,
    )
    const [free, premium] = screen.getAllByTestId("network-counter")
    expect(within(premium).getByTestId("network-counter-premium")).toHaveTextContent("Premium")
    expect(hintOf(premium)).toBe("X Premium: up to 25,000 characters")
    expect(within(free).queryByTestId("network-counter-premium")).not.toBeInTheDocument()
  })

  test("each account counts its own way and its longest part", () => {
    // An emoji weighs 2 on X, 1 grapheme on Bluesky.
    const parts = ["🙂🙂🙂", "ok"]
    expect(counterState({ connector: freeX, parts }).count).toBe(6)
    expect(counterState({ connector: bluesky, parts }).count).toBe(3)
  })

  test("a free X account over 280 is over; an account whose tier is unknown is only long", () => {
    const text = "a".repeat(300)
    expect(counterState({ connector: freeX, parts: [text] }).tone).toBe("over")
    const unread = makeConnector({ platform: "x", text_limits: xTextLimits("unknown") })
    expect(counterState({ connector: unread, parts: [text] })).toEqual({ count: 300, soft: 280, limit: 25000, tone: "long" })
    expect(counterState({ connector: basicX, parts: [text] }).tone).toBe("ok")
  })

  test("an X account whose tier is unread counts against 280 and notes that longer needs Premium", () => {
    const unread = makeConnector({ platform: "x", platform_username: "unread", text_limits: xTextLimits("unknown") })
    renderWithProviders(<NetworkCounters items={[{ connector: unread, parts: ["Hello"] }]} />)
    expect(counters()).toEqual([["x", "5 / 280"]])
    expect(hintOf(screen.getByTestId("network-counter"))).toBe("Longer needs X Premium")
  })

  test("a click picks the channel's tab", async () => {
    const picked: string[] = []
    renderWithProviders(
      <NetworkCounters items={[{ connector: threads, parts: ["Hello"] }]} onSelect={(id) => picked.push(id)} />,
    )
    screen.getByRole("button", { name: "@th: 5 of 500 characters" }).click()
    expect(picked).toEqual([threads.id])
  })

  test("the amber long state says why: X takes it only with Premium, at the account's own advice", () => {
    const unread = makeConnector({ platform: "x", platform_username: "unread", text_limits: xTextLimits("unknown") })
    renderWithProviders(
      <NetworkCounters items={[unread, basicX].map((connector) => ({ connector, parts: ["a".repeat(300)] }))} />,
    )
    const [long, ok] = screen.getAllByTestId("network-counter")
    expect(hintOf(long)).toBe("Over 280: X takes it only if this account has Premium")
    expect(hintOf(ok)).toBe("X Premium: up to 25,000 characters")
  })

  test("before the network registry loads, a connector without limits shows the count alone", () => {
    setNetworksCatalog(null)
    const bare = makeConnector({ platform: "threads", platform_username: "bare" })
    renderWithProviders(<NetworkCounters items={[{ connector: bare, parts: ["abc"] }]} />)
    expect(counters()).toEqual([["threads", "3"]])
  })

  test("groups the limit's digits the way the interface language does", () => {
    const ui: ReactElement = (
      <IntlProvider locale="de" messages={en}>
        <NetworkCounters items={[{ connector: basicX, parts: ["Hallo!"] }]} />
      </IntlProvider>
    )
    render(ui)
    const item = screen.getByTestId("network-counter-value")
    expect(item.textContent?.replace(/\s/g, " ")).toBe(`6 / ${new Intl.NumberFormat("de").format(25000)}`)
  })
})
