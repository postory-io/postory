import { act, renderHook, waitFor } from "@testing-library/react"
import type { ReactNode } from "react"
import { describe, expect, it, vi } from "vitest"

import { AuthContext } from "@/contexts/AuthContext"
import type { Element } from "@/types/elements"

import { useElements } from "./useElements"

const listElements = vi.fn()
const createElement = vi.fn()

vi.mock("@/services/elements", () => ({
  listElements: (...args: unknown[]) => listElements(...args),
  createElement: (...args: unknown[]) => createElement(...args),
  updateElement: vi.fn(),
  deleteElement: vi.fn(),
}))

const wrapper = ({ children }: { children: ReactNode }) => (
  <AuthContext.Provider value={{ user: { is_email_verified: true } } as never}>{children}</AuthContext.Provider>
)

describe("useElements", () => {
  // An element made from a chat file was missing from the chat's Elements gallery until a reload.
  it("a create in one list reaches another mounted list", async () => {
    const made = { id: "e2", slug: "anna", category: "character", images: [] } as unknown as Element
    listElements.mockResolvedValueOnce({ items: [], limit: 100 }).mockResolvedValueOnce({ items: [], limit: 100 })
    listElements.mockResolvedValue({ items: [made], limit: 100 })
    createElement.mockResolvedValue(made)

    const gallery = renderHook(() => useElements(), { wrapper })
    const dialog = renderHook(() => useElements(), { wrapper })
    await waitFor(() => expect(dialog.result.current.loaded).toBe(true))
    await waitFor(() => expect(gallery.result.current.loaded).toBe(true))

    await act(async () => { await dialog.result.current.create({} as never) })
    await waitFor(() => expect(gallery.result.current.items).toHaveLength(1), { timeout: 2000 })
  })
})
