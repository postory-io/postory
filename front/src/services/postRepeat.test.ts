import { expect, it } from "vitest"
import { describeInTz } from "@/test/support/time"
import { firstRepeatCopyAt } from "./postRepeat"

/** Clock changes in Kyiv: 28 March and 31 October 2027. Run with TZ=Europe/Kyiv. */
describeInTz("Europe/Kyiv")("a repeat's first copy over a clock change", () => {
  const first = (iso: string, interval: Parameters<typeof firstRepeatCopyAt>[1]) =>
    firstRepeatCopyAt(iso, interval)?.toISOString()

  it("keeps the local hour, as the server counts it", () => {
    expect(first("2027-03-22T07:00:00.000Z", "1w")).toBe("2027-03-29T06:00:00.000Z")
    expect(first("2027-10-25T06:00:00.000Z", "2w")).toBe("2027-11-08T07:00:00.000Z")
    expect(first("2027-03-15T07:00:00.000Z", "1m")).toBe("2027-04-15T06:00:00.000Z")
  })
  it("takes the hour after one the change skips", () => {
    expect(first("2027-03-27T01:30:00.000Z", "1d")).toBe("2027-03-28T01:30:00.000Z")
  })
})

it("a month from the 31st lands on the month's last day", () => {
  const at = firstRepeatCopyAt(new Date(2027, 0, 31, 9).toISOString(), "1m")
  expect(at).toEqual(new Date(2027, 1, 28, 9))
  expect(firstRepeatCopyAt(new Date(2027, 11, 31, 9).toISOString(), "1m")).toEqual(new Date(2028, 0, 31, 9))
})

it("has none without a time", () => {
  expect(firstRepeatCopyAt(null, "1d")).toBeNull()
  expect(firstRepeatCopyAt("soon", "1d")).toBeNull()
})
