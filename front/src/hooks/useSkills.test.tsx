import { act, renderHook, waitFor } from "@testing-library/react"
import type { ReactNode } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { AuthContext } from "@/contexts/AuthContext"
import type { Skill } from "@/types/skill"

import { useSkills } from "./useSkills"

const service = vi.hoisted(() => ({
  listSkills: vi.fn(),
  createSkill: vi.fn(),
  updateSkill: vi.fn(),
  deleteSkill: vi.fn(),
}))
vi.mock("@/services/skills", () => service)

const wrapper = ({ children }: { children: ReactNode }) => (
  <AuthContext.Provider value={{ user: { is_email_verified: true } } as never}>{children}</AuthContext.Provider>
)
const skill = (name: string) => ({ id: "s1", slug: "hooks", name }) as unknown as Skill

// The server's list, as each call leaves it.
let stored: Skill[] = []

describe("useSkills", () => {
  beforeEach(() => {
    service.listSkills.mockImplementation(async () => ({ skills: stored, limit: 50 }))
    service.createSkill.mockImplementation(async () => (stored = [skill("Hooks")])[0])
    service.updateSkill.mockImplementation(async () => (stored = [skill("Better hooks")])[0])
    service.deleteSkill.mockImplementation(async () => { stored = [] })
  })

  it("a create, an update and a delete in one list reach another mounted list", async () => {
    stored = []
    const menu = renderHook(() => useSkills(), { wrapper })
    const settings = renderHook(() => useSkills(), { wrapper })
    await waitFor(() => expect(menu.result.current.loaded && settings.result.current.loaded).toBe(true))
    const names = () => menu.result.current.skills.map((s) => s.name)

    await act(async () => { await settings.result.current.create({} as never) })
    await waitFor(() => expect(names()).toEqual(["Hooks"]))
    await act(async () => { await settings.result.current.update("s1", {} as never) })
    await waitFor(() => expect(names()).toEqual(["Better hooks"]))
    await act(async () => { await settings.result.current.remove("s1") })
    await waitFor(() => expect(names()).toEqual([]))
  })
})
