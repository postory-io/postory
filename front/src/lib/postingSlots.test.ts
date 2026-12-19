import { anySlotsOn, queueOffered, slotsOffAmong } from "./postingSlots"

const on = { id: "a", slots_enabled: true }
const off = { id: "b", slots_enabled: false }
const unknown = { id: "c" }

describe("postingSlots", () => {
  it("offers the queue only when every targeted channel has slots on", () => {
    expect(queueOffered(["a"], [on, off, unknown])).toBe(true)
    expect(queueOffered(["a", "c"], [on, off, unknown])).toBe(true)
    expect(queueOffered(["a", "b"], [on, off, unknown])).toBe(false)
    expect(queueOffered(["b"], [on, off, unknown])).toBe(false)
  })

  it("names the slots-off channels among the targets", () => {
    expect(slotsOffAmong(["a", "b", "c"], [on, off, unknown])).toEqual([off])
    expect(slotsOffAmong(["a"], [on, off])).toEqual([])
  })

  it("knows whether any channel has slots on", () => {
    expect(anySlotsOn([off])).toBe(false)
    expect(anySlotsOn([off, unknown])).toBe(true)
    expect(anySlotsOn([])).toBe(false)
  })
})
