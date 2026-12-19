import { describe, expect, it } from "vitest"
import { sessionAddedMediaIds } from "./useComposerArchive"
import type { Post, PostMedia } from "@/types/post"

// edit-mode Discard takes off only what this session added.
const m = (id: string) => ({ id }) as PostMedia
const opened = {
  media: [m("p1")],
  segments: [{ media: [m("s2a")] }, { media: [] }],
} as unknown as Pick<Post, "media" | "segments">

describe("sessionAddedMediaIds", () => {
  it("names files added on any part, never one the post opened with", () => {
    expect(sessionAddedMediaIds(opened, ["p1", "s2a", "new-p1", "new-s2", "new-unplaced", "new-s2"]))
      .toEqual(["new-p1", "new-s2", "new-unplaced"])
  })

  it("names nothing when nothing was added (a removed file is already gone)", () => {
    expect(sessionAddedMediaIds(opened, ["s2a"])).toEqual([])
  })

  it("keeps a file standing in for one the post opened with; one standing in for an added file goes", () => {
    const standIns = new Map([
      ["ai-p1", "p1"], // AI edit of part 1's file: the server took p1 off
      ["ai-ai-s2", "ai-s2"], ["ai-s2", "s2a"], // an edit of an edit keeps the chain
      ["ai-new", "new-p1"], // an edit of a file this session added
    ])
    expect(sessionAddedMediaIds(opened, ["ai-p1", "ai-ai-s2", "ai-new", "new-s2"], standIns))
      .toEqual(["ai-new", "new-s2"])
  })
})

