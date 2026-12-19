import { renderHook } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { IntlWrapper } from "@/test/render"
import type { Skill, SkillKind } from "@/types/skill"

import { useComposerSkills } from "./useComposerSkills"

const skill = (n: number, kind: SkillKind = "general"): Skill => ({
  id: `s${n}`, name: `Skill ${n}`, slug: `skill-${n}`, description: "d", instructions: "i", kind, autoApply: true, always: false, isDefault: false, enabled: true,
  order: n, lastUsedAt: null, createdAt: "2026-11-22T00:00:00Z", updatedAt: "2026-11-22T00:00:00Z",
})
const SKILLS = [skill(1), skill(2), skill(3), skill(4), skill(5, "video"), skill(6)]

const list = { loaded: true }
vi.mock("@/hooks/useSkills", () => ({
  useSkills: () => ({ skills: list.loaded ? SKILLS : [], isLoading: !list.loaded, loaded: list.loaded, markUsed: vi.fn() }),
}))
vi.mock("sonner", () => ({ toast: vi.fn() }))

/** R2-23: an element's video skill takes no room — the server applies none. */
describe("useComposerSkills room", () => {
  it("leaves room for a typed skill beside four brought ones and a brought video skill", () => {
    const brought = new Set(["skill-1", "skill-2", "skill-3", "skill-4", "skill-5"])
    const { result } = renderHook(
      () => useComposerSkills(true, { message: "/skill-6 a post", setMessage: vi.fn() }, brought),
      { wrapper: IntlWrapper },
    )
    expect(result.current.refuseOverflow()).toBe(false)
    expect(result.current.take().skills?.map((s) => s.id)).toEqual(["s6"])
  })

  it("refuses one more past five: four brought and one typed", () => {
    const brought = new Set(["skill-1", "skill-2", "skill-3", "skill-4"])
    const { result } = renderHook(
      () => useComposerSkills(true, { message: "/skill-6 a post", setMessage: vi.fn() }, brought),
      { wrapper: IntlWrapper },
    )
    expect(result.current.refuseOverflow()).toBe(false)
    expect(result.current.canAdd(SKILLS[4]!)).toBe(false)
  })
})

/** A send says which chips it holds, none too; a composer without skills says nothing. */
describe("useComposerSkills take", () => {
  it("takes [] when the text holds no chip, so a removed one applies no more", () => {
    const { result } = renderHook(
      () => useComposerSkills(true, { message: "a post", setMessage: vi.fn() }),
      { wrapper: IntlWrapper },
    )
    expect(result.current.take().skills).toEqual([])
  })

  it("takes nothing until the list is read, though the text holds a /slug", () => {
    list.loaded = false
    try {
      const { result } = renderHook(
        () => useComposerSkills(true, { message: "/skill-1 a post", setMessage: vi.fn() }),
        { wrapper: IntlWrapper },
      )
      expect(result.current.take().skills).toBeUndefined()
    } finally {
      list.loaded = true
    }
  })

  it("takes nothing when the composer has no skills", () => {
    const { result } = renderHook(
      () => useComposerSkills(false, { message: "/skill-1 a post", setMessage: vi.fn() }),
      { wrapper: IntlWrapper },
    )
    expect(result.current.take().skills).toBeUndefined()
  })
})
