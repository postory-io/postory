/** "Write for" — the default new posts go to — is saved by a delta, and an unsent pick is merged. */
import { beforeEach, expect, it, vi } from "vitest"
import { toast } from "sonner"

import { accountsDelta, mergeServerAccounts, saveChatDefault } from "./chatAccounts"
import { setChatAccounts } from "@/services/sessions"
import { ApiError } from "@/services/api"
import type { SessionDetail } from "@/types/session"

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock("@/services/sessions", () => ({ setChatAccounts: vi.fn() }))

const formatMessage = ((d: { defaultMessage: string }) => d.defaultMessage) as never
const session = { id: "s1" } as SessionDetail

beforeEach(() => vi.clearAllMocks())

it("is a delta: what was added and what was taken off, never the whole list", () => {
  expect(accountsDelta(["x", "th"], ["th", "li"])).toEqual({ add: ["li"], remove: ["x"] })
  expect(accountsDelta(["x"], ["x"])).toEqual({ add: [], remove: [] })
})

it("merges the server's move into a pick not sent yet", () => {
  // The user ticked Bluesky; a turn meanwhile added LinkedIn and took X off.
  expect(mergeServerAccounts(["x", "th", "bs"], ["x", "th"], ["th", "li"])).toEqual(["th", "bs", "li"])
  // No pick of their own: the server's list.
  expect(mergeServerAccounts(["x"], ["x"], ["x", "li"])).toEqual(["x", "li"])
})

it("sends the delta and takes the new session, with no toast and no undo: no post moved", async () => {
  vi.mocked(setChatAccounts).mockResolvedValue(session)
  const onSession = vi.fn()

  expect(await saveChatDefault({ sessionId: "s1", add: ["li"], remove: [], onSession, formatMessage })).toBe(session)

  expect(setChatAccounts).toHaveBeenCalledWith("s1", { add: ["li"], remove: [] })
  expect(onSession).toHaveBeenCalledWith(session)
  expect(toast.success).not.toHaveBeenCalled()
})

it("says why the server refused, and sends nothing for no change", async () => {
  vi.mocked(setChatAccounts).mockRejectedValue(new ApiError(409, "A chat needs at least one account.", { body: { code: "last_account" } }))
  expect(await saveChatDefault({ sessionId: "s1", remove: ["x"], onSession: vi.fn(), formatMessage })).toBeNull()
  expect(toast.error).toHaveBeenCalledWith("A chat needs at least one account.")

  vi.mocked(setChatAccounts).mockClear()
  await saveChatDefault({ sessionId: "s1", onSession: vi.fn(), formatMessage })
  expect(setChatAccounts).not.toHaveBeenCalled()
})
