import { act, renderHook } from "@testing-library/react"
import type { ReactNode } from "react"
import { IntlProvider } from "react-intl"
import { beforeEach, describe, expect, it, vi } from "vitest"

import type { MediaAsset } from "@/services/mediaLibrary"

vi.mock("@/services/mediaLibrary", () => ({ deleteMediaAssets: vi.fn() }))
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }))

import { deleteMediaAssets } from "@/services/mediaLibrary"

import { useLibraryDelete } from "./useLibraryDelete"

const file = { id: "a1", file_name: "beach.jpg", used_in_posts: 0 } as MediaAsset
const result = (over: Partial<Awaited<ReturnType<typeof deleteMediaAssets>>>) =>
  ({ deleted: [], in_use: [], failed: [], not_found: [], ...over }) as Awaited<ReturnType<typeof deleteMediaAssets>>
const wrapper = ({ children }: { children: ReactNode }) => <IntlProvider locale="en">{children}</IntlProvider>

/** A confirmed delete that did not go through; the server then finds the file in a post or an element. */
async function failedThenHeld(first: () => void, held: { post_ids: string[]; elements?: { id: string; name: string }[]; skills?: { id: string; name: string }[] }) {
  const onDeleted = vi.fn()
  const hook = renderHook(() => useLibraryDelete({ onDeleted }), { wrapper })
  first()
  act(() => hook.result.current.request([file]))
  await act(async () => { await hook.result.current.confirm().catch(() => undefined) })
  expect([...hook.result.current.failed]).toEqual(["a1"])
  vi.mocked(deleteMediaAssets).mockImplementation(async (ids, force) =>
    force ? result({ deleted: ids }) : result({ in_use: [{ id: "a1", ...held }] } as never))
  onDeleted.mockClear()
  await act(async () => { await hook.result.current.retry(file) })
  return { hook, onDeleted }
}

describe("useLibraryDelete", () => {
  beforeEach(() => { vi.mocked(deleteMediaAssets).mockReset() })

  it.each([
    ["storage refused it", "a post", () => vi.mocked(deleteMediaAssets).mockResolvedValueOnce(result({ failed: ["a1"] })),
      { post_ids: ["p7"] }, { a1: 1 }, { inElements: false, inSkills: false }],
    ["the network failed", "an element", () => vi.mocked(deleteMediaAssets).mockRejectedValueOnce(new Error("offline")),
      { post_ids: [], elements: [{ id: "b1", name: "Logo" }] }, { a1: 0 }, { inElements: true, inSkills: false }],
    ["storage refused it", "a skill", () => vi.mocked(deleteMediaAssets).mockResolvedValueOnce(result({ failed: ["a1"] })),
      { post_ids: [], skills: [{ id: "s1", name: "Hook first" }] }, { a1: 0 }, { inElements: false, inSkills: true }],
  ])("Try again after %s asks first about a file %s has taken since", async (_why, _by, first, held, posts, by) => {
    const { hook, onDeleted } = await failedThenHeld(first, held)
    expect(hook.result.current.ask).toEqual({ assets: [file], stage: "in_use", posts, ...by })
    expect(onDeleted).not.toHaveBeenCalledWith([file])

    // The user's yes to that ask deletes it.
    await act(async () => { await hook.result.current.confirm() })
    expect(onDeleted).toHaveBeenCalledWith([file])
    expect(hook.result.current.ask).toBeNull()
    expect(vi.mocked(deleteMediaAssets).mock.calls).toEqual([[["a1"], false], [["a1"], false], [["a1"], true]])
  })

  it("Try again deletes a file nothing holds with no new confirm", async () => {
    const onDeleted = vi.fn()
    const { result: hook } = renderHook(() => useLibraryDelete({ onDeleted }), { wrapper })
    vi.mocked(deleteMediaAssets).mockResolvedValue(result({ deleted: ["a1"] }))
    await act(async () => { await hook.current.retry(file) })
    expect(onDeleted).toHaveBeenCalledWith([file])
    expect(hook.current.ask).toBeNull()
  })
})
