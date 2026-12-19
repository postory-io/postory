import { describe, expect, it } from "vitest"
import type { SessionPost } from "@/types/session"
import { defaultImageTarget, whereOptions } from "./imageMode/imageWhere"
import { boardSelection, inBoardOrder, selectionNumbers, storedSelection, withSelection } from "./boardSelection"
import { createIntl } from "react-intl"
import en from "@/locales/en.json"

const posts = [{ id: "p1" }, { id: "p2" }, { id: "p3" }] as SessionPost[]
const intl = createIntl({ locale: "en", messages: en as Record<string, string> })

// The ticked posts the chat shows and acts on.
describe("boardSelection", () => {
  it("is the ticked posts on the board, in board order", () => {
    expect(boardSelection({ posts, selectedPostId: null, selectedPostIds: ["p3", "gone", "p1"] })).toEqual(["p1", "p3"])
    expect(boardSelection({ posts, selectedPostId: "p2", selectedPostIds: [] })).toEqual(["p2"])
  })

  it("is none on a board of fewer than two posts, though the server holds one", () => {
    const one = { posts: [posts[0]], selectedPostId: "p1", selectedPostIds: [] }
    expect(boardSelection(one)).toEqual([])
    expect(storedSelection(one)).toEqual(["p1"])
    expect(boardSelection(null)).toEqual([])
  })

  it("writes one post as the single key and several as the list, as the server does", () => {
    const session = { posts, selectedPostId: null, selectedPostIds: [] as string[] }
    expect(withSelection(session, ["p2"])).toMatchObject({ selectedPostId: "p2", selectedPostIds: ["p2"] })
    expect(withSelection(session, ["p1", "p3"])).toMatchObject({ selectedPostId: null, selectedPostIds: ["p1", "p3"] })
    expect(inBoardOrder(posts, ["p3", "p1", "x"])).toEqual(["p1", "p3"])
    expect(selectionNumbers(posts, ["p3", "p1"])).toEqual([1, 3])
  })
})

describe("an image's default place with the selection", () => {
  it("is the one ticked post, the only post, else the chat — several too", () => {
    expect(defaultImageTarget(posts, ["p2"])).toEqual({ kind: "post", postId: "p2" })
    expect(defaultImageTarget(posts, ["p1", "p3"])).toEqual({ kind: "chat" })
    expect(defaultImageTarget([posts[0]], [])).toEqual({ kind: "post", postId: "p1" })
    expect(whereOptions(posts, ["p1", "p3"], intl, true)[0].hint).toBe("Several selected, stays in chat")
  })
})
