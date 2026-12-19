import { describe, expect, it } from "vitest"
import { chatMaxChars, lengthOptionsFor } from "./lengthOptions"

const x = { id: "x", platform: "x", text_limits: { limit: 280, publish_limit: 280 } }
const premium = { id: "xp", platform: "x", text_limits: { limit: 25000, publish_limit: 25000 } }
const threads = { id: "t", platform: "threads", text_limits: { limit: 500, publish_limit: 500 } }

describe("the Length choices (1,000 offered for an X post)", () => {
  it("offers only lengths the chat's accounts take, the widest of them", () => {
    const values = (ids: string[]) => lengthOptionsFor(chatMaxChars([x, premium, threads] as never, ids)).map((o) => o.value)
    expect(values(["x"])).toEqual(["100", "280"])
    expect(values(["x", "t"])).toEqual(["100", "280", "300", "500"])
    expect(values(["xp"])).toContain("2500")
    expect(values([])).toContain("2500")
  })
})
