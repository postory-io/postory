import { describe, expect, it } from "vitest"

import { listCardPhase, placementPhase, placementStatusKind, postCardActions } from "./postCardActions"

describe("postCardActions (one card, every surface)", () => {
  it("gives the chat card and the list card the same quick buttons and primary, in the same order", () => {
    for (const phase of ["draft", "scheduled", "failed", "published"] as const) {
      const chat = postCardActions({ surface: "chat", phase, canAddPart: true })
      const list = postCardActions({ surface: "list", phase, canAddPart: true })
      expect(chat.quick).toEqual(list.quick)
      expect(chat.primary).toEqual(list.primary)
    }
    expect(postCardActions({ surface: "list", phase: "draft", canAddPart: true }).quick).toEqual(["media", "recreate", "format", "copy", "add_part"])
  })

  // Format on the chat and list cards, between Recreate and Copy; a Compact row has no buttons.
  it("puts Format on the chat and list cards, between Recreate and Copy, while the post can still change", () => {
    for (const surface of ["chat", "list"] as const) {
      for (const phase of ["draft", "scheduled", "failed"] as const) {
        expect(postCardActions({ surface, phase, canAddPart: true }).quick).toEqual(["media", "recreate", "format", "copy", "add_part"])
      }
      expect(postCardActions({ surface, phase: "published" }).quick).not.toContain("format")
      expect(postCardActions({ surface, phase: "publishing" }).quick).not.toContain("format")
    }
    expect(postCardActions({ surface: "list", phase: "draft", archived: true }).quick).not.toContain("format")
    expect(postCardActions({ surface: "compact", phase: "draft" }).quick).toEqual([])
  })

  it("picks one primary by status: Queue, Reschedule, Retry, none once out", () => {
    const primary = (phase: Parameters<typeof postCardActions>[0]["phase"]) => postCardActions({ surface: "list", phase }).primary
    expect(primary("draft")).toBe("queue")
    expect(primary("scheduled")).toBe("reschedule")
    expect(primary("failed")).toBe("retry")
    expect(primary("published")).toBeNull()
    expect(primary("publishing")).toBeNull()
    expect(postCardActions({ surface: "list", phase: "draft", archived: true }).primary).toBeNull()
  })

  it("keeps a post that went out to Recreate and Copy: nothing to add to it", () => {
    expect(postCardActions({ surface: "chat", phase: "published", canAddPart: true }).quick).toEqual(["recreate", "copy"])
  })

  it("offers Add post only where the network takes a second part, media not on a thread's card", () => {
    expect(postCardActions({ surface: "list", phase: "draft", canAddPart: false }).quick).not.toContain("add_part")
    expect(postCardActions({ surface: "chat", phase: "draft", canMedia: false }).quick).not.toContain("media")
  })

  it("puts Ghost in the list's menu on Threads only, never on a Compact row or the chat card (its Settings hold it)", () => {
    expect(postCardActions({ surface: "list", phase: "draft", canGhost: true }).menu.main).toContain("ghost")
    expect(postCardActions({ surface: "list", phase: "draft", canGhost: false }).menu.main).not.toContain("ghost")
    expect(postCardActions({ surface: "compact", phase: "draft", canGhost: true }).menu.main).not.toContain("ghost")
    expect(postCardActions({ surface: "chat", phase: "draft", canGhost: true }).menu.main).not.toContain("ghost")
  })

  // Open in editor and the move that removes the post are icons at the card's top.
  it("puts Open and Delete on the chat card's top, Open and Archive (Delete permanently in the Archive) on the list's", () => {
    expect(postCardActions({ surface: "chat", phase: "draft" }).top).toEqual(["open", "delete"])
    // Not saved yet: Save as draft between them; never on the list.
    expect(postCardActions({ surface: "chat", phase: "draft", canSave: true }).top).toEqual(["open", "save", "delete"])
    expect(postCardActions({ surface: "list", phase: "draft", canSave: true }).top).toEqual(["open", "archive"])
    expect(postCardActions({ surface: "chat", phase: "published" }).top).toEqual(["open", "delete"])
    // Still going out: nothing to open yet.
    expect(postCardActions({ surface: "chat", phase: "publishing" }).top).toEqual(["delete"])
    expect(postCardActions({ surface: "list", phase: "scheduled" }).top).toEqual(["open", "archive"])
    expect(postCardActions({ surface: "list", phase: "published" }).top).toEqual(["open"])
    expect(postCardActions({ surface: "list", phase: "draft", archived: true }).top).toEqual(["open", "delete_permanently"])
  })

  it("leaves in the menu only what the top icons do not hold", () => {
    expect(postCardActions({ surface: "chat", phase: "draft", canDuplicate: false }).menu).toEqual({ main: [], end: [] })
    expect(postCardActions({ surface: "chat", phase: "draft" }).menu).toEqual({ main: [], end: [] })
    expect(postCardActions({ surface: "chat", phase: "published", canDuplicate: false }).menu).toEqual({ main: ["published"], end: [] })
    expect(postCardActions({ surface: "list", phase: "scheduled" }).menu).toEqual({ main: ["publish_now", "open_in_chat", "duplicate", "copy_link"], end: ["to_drafts"] })
    expect(postCardActions({ surface: "list", phase: "draft", archived: true }).menu).toEqual({ main: ["duplicate"], end: ["restore"] })
    expect(postCardActions({ surface: "list", phase: "published" }).menu).toEqual({ main: ["duplicate", "copy_link", "published"], end: [] })
  })

  it("gives a post part-way out the published rows, on every surface; one with nothing out yet, none", () => {
    for (const surface of ["chat", "list", "compact"] as const) {
      expect(postCardActions({ surface, phase: "publishing", partlyOut: true }).menu.main).toContain("published")
      expect(postCardActions({ surface, phase: "publishing" }).menu.main).not.toContain("published")
      expect(postCardActions({ surface, phase: "scheduled", partlyOut: true }).menu.main).not.toContain("published")
    }
  })

  // Each surface declares its moves — no Duplicate on the chat card, the list keeps it.
  it("offers a stop on every surface while something of the post may still wait", () => {
    for (const surface of ["chat", "list", "compact"] as const) {
      expect(postCardActions({ surface, phase: "publishing", canStop: true }).menu.main).toContain("stop");
      expect(postCardActions({ surface, phase: "publishing" }).menu.main).not.toContain("stop");
    }
  });

  it("offers Duplicate on the list's card and Compact row, never on the chat card", () => {
    for (const phase of ["draft", "scheduled", "published"] as const) {
      const chat = postCardActions({ surface: "chat", phase, canDuplicate: true })
      expect([...chat.top, ...chat.menu.main, ...chat.menu.end]).not.toContain("duplicate")
      expect(postCardActions({ surface: "list", phase, canDuplicate: true }).menu.main).toContain("duplicate")
      expect(postCardActions({ surface: "compact", phase, canDuplicate: true }).menu.main).toContain("duplicate")
    }
    // A published chat card's "⋯" holds its own rows (View on network, Stats) and nothing else.
    expect(postCardActions({ surface: "chat", phase: "published" }).menu).toEqual({ main: ["published"], end: [] })
  })

  // Publish now in the menu of every list view, while the post is still to go out.
  it("offers Publish now on a draft or scheduled post's list menus, never once it went out, failed or was archived", () => {
    for (const surface of ["list", "compact"] as const) {
      const main = (input: Omit<Parameters<typeof postCardActions>[0], "surface">) => postCardActions({ surface, ...input }).menu.main
      expect(main({ phase: "draft" })).toContain("publish_now")
      expect(main({ phase: "scheduled" })).toContain("publish_now")
      for (const phase of ["publishing", "published", "failed"] as const) expect(main({ phase })).not.toContain("publish_now")
      expect(main({ phase: "draft", archived: true })).not.toContain("publish_now")
    }
  })

  it("gives the Compact row no buttons: its menu keeps Open and Archive", () => {
    const compact = postCardActions({ surface: "compact", phase: "scheduled" })
    expect(compact.quick).toEqual([])
    expect(compact.primary).toBeNull()
    expect(compact.top).toEqual([])
    expect(compact.menu).toEqual({ main: ["open", "publish_now", "open_in_chat", "duplicate", "copy_link"], end: ["to_drafts", "archive"] })
  })

  it("reads a phase from the list's status and the chat's placement", () => {
    expect(listCardPhase("reminder", false)).toBe("scheduled")
    expect(listCardPhase("draft", true)).toBe("published")
    expect(listCardPhase("draft", false, true)).toBe("scheduled")
    expect(placementPhase(null)).toBe("draft")
    expect(placementPhase({ state: "queued" })).toBe("scheduled")
    expect(placementStatusKind({ state: "published", deleted: true })).toBe("deleted")
  })
})
