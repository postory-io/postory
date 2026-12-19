import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { MAX_CHAT_MESSAGE_CHARS } from "@/components/chat/chatMessageLimit"
import { UNSENT_WRITE_MS, clearUnsent, dropUnsentExcept, flushUnsent, readUnsent, unsentKey, writeUnsent } from "./unsentDraft"

const HOME_A = unsentKey("a", "home")!
const CHAT_A = unsentKey("a", { sessionId: "s1" })!
const HOME_B = unsentKey("b", "home")!

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  dropUnsentExcept(null)
  vi.useRealTimers()
})

describe("a composer's unsent message", () => {
  it("is written once the typing pauses, under its user and composer alone", () => {
    writeUnsent(HOME_A, "Hel")
    writeUnsent(HOME_A, "Hello")
    expect(sessionStorage.getItem(HOME_A)).toBeNull()
    vi.advanceTimersByTime(UNSENT_WRITE_MS)
    expect(sessionStorage.getItem(HOME_A)).toBe("Hello")
    expect(readUnsent(HOME_A)).toBe("Hello")
    expect(readUnsent(CHAT_A)).toBeNull()
    expect(readUnsent(HOME_B)).toBeNull()
    expect(unsentKey(undefined, "home")).toBeNull()
  })

  it("a page going away writes what waits; a clear drops it", () => {
    writeUnsent(HOME_A, "Hello")
    flushUnsent(HOME_A)
    expect(sessionStorage.getItem(HOME_A)).toBe("Hello")
    writeUnsent(HOME_A, "Hello again")
    clearUnsent(HOME_A)
    vi.advanceTimersByTime(UNSENT_WRITE_MS)
    expect(sessionStorage.getItem(HOME_A)).toBeNull()
  })

  it.each([
    ["at the composer's limit", MAX_CHAT_MESSAGE_CHARS],
    ["over it (held there, not sendable)", MAX_CHAT_MESSAGE_CHARS + 5],
  ])("comes back whole %s", (_, length) => {
    const text = "a".repeat(length - 4) + "tail"
    writeUnsent(HOME_A, text)
    flushUnsent(HOME_A)
    expect(sessionStorage.getItem(HOME_A) === text).toBe(true)
    expect(readUnsent(HOME_A) === text).toBe(true)
  })

  it("nothing of blanks comes back", () => {
    sessionStorage.setItem(HOME_A, "  ")
    expect(readUnsent(HOME_A)).toBeNull()
  })

  it("another account keeps only its own; a sign-out drops all, waiting writes too, and nothing else in the tab", () => {
    sessionStorage.setItem("postory.startDraft", "kept")
    writeUnsent(HOME_A, "A")
    writeUnsent(HOME_B, "B")
    flushUnsent(HOME_A)
    dropUnsentExcept("b")
    vi.advanceTimersByTime(UNSENT_WRITE_MS)
    expect(sessionStorage.getItem(HOME_A)).toBeNull()
    expect(sessionStorage.getItem(HOME_B)).toBe("B")
    writeUnsent(HOME_B, "B2")
    dropUnsentExcept(null)
    vi.advanceTimersByTime(UNSENT_WRITE_MS)
    expect(sessionStorage.getItem(HOME_B)).toBeNull()
    expect(sessionStorage.getItem("postory.startDraft")).toBe("kept")
  })

  it("storage that refuses (an in-app browser) breaks nothing", () => {
    const refuse = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota")
    })
    writeUnsent(HOME_A, "Hello")
    expect(() => flushUnsent(HOME_A)).not.toThrow()
    expect(readUnsent(HOME_A)).toBeNull()
    refuse.mockRestore()
  })
})
