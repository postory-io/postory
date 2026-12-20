/** The board and the saved posts behind its cards: told once when a turn changed one, never round and round between two chats. */
import { act, renderHook } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { useState } from "react"
import { notifyPostChanged, onPostChanged } from "@/lib/postChanged"
import type { SessionDetail, SessionPost } from "@/types/session"
import { useBoardPostSync } from "./useBoardPostSync"

const board = (id: string, updatedAt: string, mediaRev = 0) => ({
  id, posts: [{ id: `${id}-card`, savedDraftId: "draft-1", updatedAt, mediaRev } as SessionPost],
}) as SessionDetail

const offs: (() => void)[] = []
afterEach(() => { offs.splice(0).forEach((off) => off()) })
function listen() {
  const heard = vi.fn()
  offs.push(onPostChanged(heard))
  return heard
}

describe("useBoardPostSync", () => {
  it("tells a changed saved post once, at the turn's end", () => {
    const heard = listen()
    const { rerender } = renderHook(({ s, busy }) => useBoardPostSync(s, busy, vi.fn()), { initialProps: { s: board("c1", "1"), busy: false } })
    expect(heard).not.toHaveBeenCalled()
    rerender({ s: board("c1", "2"), busy: true })
    expect(heard).not.toHaveBeenCalled()
    rerender({ s: board("c1", "3"), busy: false })
    expect(heard).toHaveBeenCalledTimes(1)
    expect(heard).toHaveBeenCalledWith(expect.objectContaining({ postId: "draft-1" }))
  })

  it("tells what a turn already running when the chat opened left behind", () => {
    const heard = listen()
    const { rerender } = renderHook(({ s, busy }) => useBoardPostSync(s, busy, vi.fn()), {
      initialProps: { s: null as SessionDetail | null, busy: true },
    })
    rerender({ s: board("c1", "2"), busy: false })
    expect(heard).toHaveBeenCalledTimes(1)
    rerender({ s: board("c1", "2"), busy: false })
    expect(heard).toHaveBeenCalledTimes(1)
  })

  it("tells of a new image alone", () => {
    const heard = listen()
    const { rerender } = renderHook(({ s }) => useBoardPostSync(s, false, vi.fn()), { initialProps: { s: board("c1", "1", 0) } })
    rerender({ s: board("c1", "1", 1) })
    expect(heard).toHaveBeenCalledTimes(1)
  })

  it("two chats on one post: each reads the other's change and answers nothing", async () => {
    let server = "1"
    const reads = { c1: 0, c2: 0 }
    const useChat = (id: "c1" | "c2") => {
      const [session, setSession] = useState(() => board(id, server))
      useBoardPostSync(session, false, (onRead) => {
        reads[id] += 1
        const data = board(id, server)
        onRead(data)
        setSession(data)
      })
      return setSession
    }
    const one = renderHook(() => useChat("c1"))
    renderHook(() => useChat("c2"))
    const heard = listen()
    server = "2"
    await act(async () => { one.result.current(board("c1", "2")) })
    expect(heard).toHaveBeenCalledTimes(1)
    expect(reads).toEqual({ c1: 0, c2: 1 })
    server = "3"
    await act(async () => { notifyPostChanged({ postId: "draft-1", from: "a post window" }) })
    expect(heard).toHaveBeenCalledTimes(2)
    expect(reads).toEqual({ c1: 1, c2: 2 })
  })

  it("does not read for a post its board does not hold", () => {
    const reread = vi.fn()
    renderHook(() => useBoardPostSync(board("c1", "1"), false, reread))
    act(() => notifyPostChanged({ postId: "other" }))
    expect(reread).not.toHaveBeenCalled()
  })
})
