import { isAgentWrite } from "./provenance"

describe("isAgentWrite", () => {
  it("is true for an AI app and an API key", () => {
    expect(["mcp", "api"].map(isAgentWrite)).toEqual([true, true])
  })

  it("is false for the user's own writes and for no provenance", () => {
    expect(["web", "chat", "duplicate", "session", "", null, undefined].map(isAgentWrite)).toEqual(
      [false, false, false, false, false, false, false],
    )
  })
})
