import { describe, expect, it } from "vitest"

import type { ToolConnection } from "@/services/toolConnectors"

import { connectorChoices, connectorQueryAt, connectorTokens } from "./connectorTokens"

const conn = (id: string, name: string, chat_slug: string) => ({ id, name, chat_slug }) as ToolConnection

describe("connector tokens", () => {
  it("each connection's slug is the server's chat_slug", () => {
    const slugs = connectorChoices([conn("1", "Notion", "notion"), conn("2", "Acme CRM", "acme-crm-ab12")]).map((one) => one.slug)
    expect(slugs).toEqual(["notion", "acme-crm-ab12"])
  })

  it("reads @slug after a blank or an opener, never inside an address", () => {
    expect(connectorTokens("Use @notion, (@acme-crm) me@notion.so @notion_x")).toEqual([
      { start: 4, slug: "notion" }, { start: 14, slug: "acme-crm" },
    ])
  })

  it("the query: @ alone and @letters; none glued to a word", () => {
    expect(connectorQueryAt("Use @", 5)).toEqual({ start: 4, end: 5, query: "" })
    expect(connectorQueryAt("@no", 3)).toEqual({ start: 0, end: 3, query: "no" })
    expect(connectorQueryAt("me@no", 5)).toBeNull()
    expect(connectorQueryAt("@5", 2)).toBeNull()
  })
})
