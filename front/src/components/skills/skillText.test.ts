import { describe, expect, it } from "vitest"

import type { Skill } from "@/types/skill"

import {
  addSkillSlug, appliesItself, cleanSlug, matchSkills, ownTextLength, removeSkillSlug, removeSlashQuery, replaceSlashQuery, searchSkills, skillTextParts, slashQueryAt,
  slugifySkillName, typedSkills, typedSlugs, withSkillSlugs,
} from "./skillText"

const skill = (slug: string, name: string, extra: Partial<Skill> = {}): Skill => ({
  id: `id-${slug}`, name, slug, description: "", instructions: "x", kind: "general", autoApply: true, always: false, isDefault: false, enabled: true,
  order: 0, lastUsedAt: null, createdAt: "", updatedAt: "", ...extra,
})

describe("slashQueryAt", () => {
  it("opens on / at the start or after whitespace, never inside a word, URL or path", () => {
    expect(slashQueryAt("/ho", 3)).toEqual({ start: 0, end: 3, query: "ho" })
    expect(slashQueryAt("write /", 7)).toEqual({ start: 6, end: 7, query: "" })
    expect(slashQueryAt("line\n/хук", 9)).toEqual({ start: 5, end: 9, query: "хук" })
    expect(slashQueryAt("and/or", 6)).toBeNull()
    expect(slashQueryAt("see https://x.com/a", 19)).toBeNull()
    expect(slashQueryAt("/usr/bin", 8)).toBeNull()
    // The caret past a space: the query is over.
    expect(slashQueryAt("/hook ", 6)).toBeNull()
  })
})

describe("removeSlashQuery", () => {
  it("takes the /query out with one space, the caret where it was", () => {
    expect(removeSlashQuery("write /hoo about", { start: 6, end: 10, query: "hoo" })).toEqual({ value: "write about", caret: 6 })
    expect(removeSlashQuery("/hoo write", { start: 0, end: 4, query: "hoo" })).toEqual({ value: "write", caret: 0 })
    expect(removeSlashQuery("write /", { start: 6, end: 7, query: "" })).toEqual({ value: "write ", caret: 6 })
  })
})

describe("matchSkills", () => {
  const hook = skill("hook-first", "Hook first", { order: 0 })
  const avatar = skill("profile-avatar", "Profile avatar", { order: 1, lastUsedAt: "2026-11-22T08:00:00Z" })
  const uk = skill("pryvit", "Привіт світ", { order: 2 })

  it("lists last used first, then the user's order", () => {
    expect(matchSkills([hook, uk, avatar], "").map((s) => s.slug)).toEqual(["profile-avatar", "hook-first", "pryvit"])
  })

  it("filters by slug or name, case ignored, Cyrillic names too; a start first", () => {
    expect(matchSkills([hook, avatar, uk], "HOOK").map((s) => s.slug)).toEqual(["hook-first"])
    expect(matchSkills([hook, avatar, uk], "світ").map((s) => s.slug)).toEqual(["pryvit"])
    // Both only contain "f": last used first.
    expect(matchSkills([hook, avatar, uk], "f").map((s) => s.slug)).toEqual(["profile-avatar", "hook-first"])
    // "hook" starts Hook first; Avatar hook only contains it.
    expect(matchSkills([hook, avatar, skill("first-aid", "Avatar hook")], "hook").map((s) => s.slug)).toEqual(["hook-first", "first-aid"])
    expect(matchSkills([hook, avatar, uk], "zzz")).toEqual([])
  })
})

describe("typedSkills", () => {
  const hook = skill("hook-first", "Hook first")
  const noAi = skill("no-ai-isms", "No AI-isms")

  it("an exact /slug of the user's own skill is a skill of the message, in its order, once; the text keeps it", () => {
    expect(typedSkills("/no-ai-isms write /Hook-First about /hook-first coffee", [hook, noAi])).toEqual([noAi, hook])
  })

  it("never an unknown, partial or glued /slug", () => {
    expect(typedSkills("/hook write", [hook])).toEqual([])
    expect(typedSkills("a/hook-first b /hook-firsts", [hook])).toEqual([])
  })

  it("past the cap a /slug is text alone", () => {
    expect(typedSkills("a /hook-first /no-ai-isms", [hook, noAi], { max: 1 })).toEqual([hook])
  })
})

describe("skillTextParts", () => {
  it("cuts the text into plain runs and the user's /slugs", () => {
    expect(skillTextParts("/hook-first write /x about\n/no-ai-isms", new Set(["hook-first", "no-ai-isms"]))).toEqual([
      { text: "/hook-first", skill: true }, { text: " write /x about\n", skill: false }, { text: "/no-ai-isms", skill: true },
    ])
    expect(skillTextParts("plain", new Set(["a"]))).toEqual([{ text: "plain", skill: false }])
  })
})

describe("the panel's toggle and the menu's pick edit the text", () => {
  it("adds /slug at the end after one space, and takes every one out with one separator", () => {
    expect(addSkillSlug("write about coffee  ", "hook-first")).toBe("write about coffee /hook-first ")
    expect(addSkillSlug("", "hook-first")).toBe("/hook-first ")
    expect(removeSkillSlug("/hook-first write /hook-first about", "hook-first")).toBe("write about")
    expect(removeSkillSlug("write  /Hook-First", "hook-first")).toBe("write ")
  })

  it("puts the picked /slug in place of the /query, the caret after it", () => {
    expect(replaceSlashQuery("write /ho about", { start: 6, end: 9, query: "ho" }, "hook-first"))
      .toEqual({ value: "write /hook-first about", caret: 18 })
    expect(replaceSlashQuery("/", { start: 0, end: 1, query: "" }, "a")).toEqual({ value: "/a ", caret: 3 })
  })
})

describe("slugifySkillName", () => {
  it("derives the server's slug: kebab-case, Cyrillic romanized", () => {
    expect(slugifySkillName("Hook first!")).toBe("hook-first")
    expect(slugifySkillName("Привіт світ")).toBe("pryvit-svit")
    expect(slugifySkillName("Café — déjà vu")).toBe("cafe-deja-vu")
    expect(slugifySkillName("🙂")).toBe("")
  })

  it("cleans a typed slug; a trailing hyphen stays while typing", () => {
    expect(cleanSlug("/My Skill")).toBe("my-skill")
    expect(cleanSlug("my-", { trim: false })).toBe("my-")
  })
})

describe("searchSkills", () => {
  const list = [
    skill("hook-first", "Hook first", { description: "Rewrites your opening line" }),
    skill("quote-card", "Quote card", { description: "Makes an image with a quote", kind: "image" }),
    skill("no-ai-isms", "No AI-isms", { description: "Cleans out AI clichés" }),
  ]
  it("finds by name or description, case ignored, keeping the order", () => {
    expect(searchSkills(list, "QUOTE").map((s) => s.slug)).toEqual(["quote-card"])
    expect(searchSkills(list, "image").map((s) => s.slug)).toEqual(["quote-card"])
    expect(searchSkills(list, "clichés").map((s) => s.slug)).toEqual(["no-ai-isms"])
    expect(searchSkills(list, "line ").map((s) => s.slug)).toEqual(["hook-first"])
  })
  it("needs every word; blank finds all; nothing found is empty", () => {
    expect(searchSkills(list, "makes quote").map((s) => s.slug)).toEqual(["quote-card"])
    expect(searchSkills(list, "makes hook")).toEqual([])
    expect(searchSkills(list, "   ")).toBe(list)
    expect(searchSkills(list, "zzz")).toEqual([])
  })
})

describe("the /slugs a text holds", () => {
  it("reads every typed /slug, known or not", () => {
    expect([...typedSlugs("/Hook-First write /x-y now, not a/b or //c")]).toEqual(["hook-first", "x-y"])
  })

  it("puts the skills a text does not name yet at its start, in order", () => {
    expect(withSkillSlugs("End with a question.", ["hook-first", "no-ai-isms"])).toBe("/hook-first /no-ai-isms End with a question.")
    expect(withSkillSlugs("/no-ai-isms End.", ["hook-first", "no-ai-isms"])).toBe("/hook-first /no-ai-isms End.")
    expect(withSkillSlugs("", ["hook-first"])).toBe("/hook-first ")
    const typed = "Be brief /hook-first"
    expect(withSkillSlugs(typed, ["hook-first"])).toBe(typed)
    expect(withSkillSlugs(typed, [])).toBe(typed)
  })
})

describe("ownTextLength", () => {
  const slugs = new Set(["viral-post"])
  const brand = new Set(["logo"])
  it.each([
    ["", 0],
    ["hello", 5],
    ["/viral-post ", 0],
    ["/viral-post hello", 5],
    ["hello /viral-post", 5],
    ["write /viral-post now", 9],
    ["use @logo and /viral-post here", 12],
    ["/viral-post @logo hi", 2],
    ["/unknown hi", 11],
    ["pay $50", 7],
  ])("counts %j as %i", (text, count) => {
    expect(ownTextLength(text, slugs, brand)).toBe(count)
  })
})

describe("appliesItself (the gallery's Auto)", () => {
  it("is every skill used automatically in the chat, Fix & Format too, never one switched off", () => {
    expect(appliesItself(skill("viral-post", "Viral", { isDefault: true }), true)).toBe(true)
    expect(appliesItself(skill("fix-format", "Fix", { isDefault: true }), true)).toBe(true)
    expect(appliesItself(skill("mine", "Mine", { autoApply: false }), true)).toBe(false)
    expect(appliesItself(skill("mine", "Mine", { enabled: false }), true)).toBe(false)
  })

  it("is only an always skill in the image and video windows, never the posts' Writing style", () => {
    expect(appliesItself(skill("mine", "Mine"), false)).toBe(false)
    expect(appliesItself(skill("mine", "Mine", { always: true }), false)).toBe(true)
    expect(appliesItself(skill("writing-style", "Style", { always: true, isDefault: true }), false)).toBe(false)
  })
})
