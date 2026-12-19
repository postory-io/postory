import { describe, expect, it } from "vitest"

import { skillTextParts } from "@/components/skills/skillText"
import { replaceQuery } from "@/components/skills/textMenuQuery"
import type { Element } from "@/types/elements"

import cases from "@/components/chat/atTokenCases.json"
import { addElementSlug, elementItemUses, elementQueryAt, matchElements, removeElementSlug, typedElements } from "./elementTokens"

const item = (slug: string, name: string, extra: Partial<Element> = {}): Element => ({
  id: `id-${slug}`, name, slug, category: "other", text: "x", images: [], order: 0, lastUsedAt: null, createdAt: "", updatedAt: "", voice: null, locations: [], props: [], characters: [], ...extra,
})

describe("an element's @slug, drawn in colour as the server reads it", () => {
  const slugs = new Set(cases.slugs)
  it.each(cases.cases.map((one) => [one.text, one.marked]))("%s", (text, marked) => {
    const drawn = skillTextParts(text, new Set(), slugs).map((part) => (part.skill ? `⟦${part.text.slice(1).toLowerCase()}⟧` : part.text)).join("")
    expect(drawn).toBe(marked)
  })

  it("is drawn beside the /slugs, in the text's order", () => {
    expect(skillTextParts("@logo, /hook-first @brand", new Set(["hook-first"]), slugs).filter((part) => part.skill).map((part) => part.text))
      .toEqual(["@logo", "/hook-first", "@brand"])
  })

  it("names the user's items in the text's order, each once", () => {
    const items = [item("logo", "Logo"), item("brand", "Brand")]
    expect(typedElements("@brand @tsla @logo, @BRAND $logo", items).map((one) => one.slug)).toEqual(["brand", "logo"])
  })
})

describe("elementQueryAt", () => {
  const at = (value: string) => elementQueryAt(value, value.length)
  it("opens on @ alone or with a letter, at the start, after a space, an opening bracket or a quote", () => {
    expect(at("@")).toEqual({ start: 0, end: 1, query: "" })
    expect(at("@b")).toEqual({ start: 0, end: 2, query: "b" })
    expect(at("write (@brand-na")).toEqual({ start: 7, end: 16, query: "brand-na" })
    expect(at("про «@лог")).toEqual({ start: 5, end: 9, query: "лог" })
    for (const text of ["$b", "@5", "@50k", "US@br", "@@br", "@br ", "@br,", "@br/x"]) expect(at(text)).toBeNull()
  })
})

describe("matchElements", () => {
  const name = item("brand-name", "Brand name")
  const color = item("main", "Основний колір", { order: 1 })
  const used = item("background", "Photo", { order: 2, lastUsedAt: "2026-11-30T08:00:00Z" })
  const slugs = (query: string) => matchElements([name, color, used], query).map((one) => one.slug)

  it("finds by the slug's start or a name word's, Cyrillic too; last used first; a middle finds nothing", () => {
    expect(slugs("b")).toEqual(["background", "brand-name"])
    expect(slugs("BR")).toEqual(["brand-name"])
    expect(slugs("nam")).toEqual(["brand-name"])
    expect(slugs("кол")).toEqual(["main"])
    expect(slugs("rand")).toEqual([])
    expect(slugs("tsla")).toEqual([])
  })
})

describe("a pick and a panel tile edit the text", () => {
  it("puts @slug in place of the query, the space after it reused", () => {
    expect(replaceQuery("about @br now", { start: 6, end: 9, query: "br" }, "@brand")).toEqual({ value: "about @brand now", caret: 13 })
    expect(replaceQuery("@br", { start: 0, end: 3, query: "br" }, "@brand")).toEqual({ value: "@brand ", caret: 7 })
  })

  it("adds @slug at the end and takes every one out with one separator", () => {
    expect(addElementSlug("about", "brand")).toBe("about @brand ")
    expect(removeElementSlug("@brand about @Brand, now", "brand")).toBe("about, now")
    expect(removeElementSlug("@brand-name stays", "brand")).toBe("@brand-name stays")
  })
})

describe("elementItemUses", () => {
  it("names the skills whose instructions hold the @slug", () => {
    expect(elementItemUses(
      "logo",
      [{ name: "Hook", instructions: "Use @logos" }, { name: "Card", instructions: "(@logo)" }, { name: "Launch", instructions: "Add @logo." },
        { name: "Old", instructions: "Add $logo." }],
    )).toEqual(["Card", "Launch"])
  })
})
