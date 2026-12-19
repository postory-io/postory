import { describe, expect, test } from "vitest"

import { reconcileActiveCopyTarget } from "./postVariantState"

describe("reconcileActiveCopyTarget", () => {
  test("one account edits its existing override without rewriting Original", () => {
    const overrides = { accountA: "Copy for A", accountB: "Copy for B" }

    expect(
      reconcileActiveCopyTarget(new Set(["accountA"]), overrides, "shared"),
    ).toBe("accountA")
    expect(overrides).toEqual({ accountA: "Copy for A", accountB: "Copy for B" })
  })

  test("one inheriting account: its tab stays open before Edit only for", () => {
    expect(
      reconcileActiveCopyTarget(new Set(["accountA"]), { accountB: "Copy for B" }, "accountA"),
    ).toBe("accountA")
    // Opened on All channels, it stays on the shared text.
    expect(
      reconcileActiveCopyTarget(new Set(["accountA"]), { accountB: "Copy for B" }, "shared"),
    ).toBe("shared")
    // "All channels" picked: the pin keeps it there.
    expect(
      reconcileActiveCopyTarget(new Set(["accountA"]), {}, "accountA", true),
    ).toBe("shared")
  })

  test("re-adding accounts preserves the user's valid active version", () => {
    const overrides = { accountA: "Copy for A", accountB: "Copy for B" }
    const afterDeselect = reconcileActiveCopyTarget(
      new Set(["accountA"]),
      overrides,
      "shared",
    )

    expect(afterDeselect).toBe("accountA")
    expect(
      reconcileActiveCopyTarget(
        new Set(["accountA", "accountB"]),
        overrides,
        afterDeselect,
      ),
    ).toBe("accountA")
    expect(overrides).toEqual({ accountA: "Copy for A", accountB: "Copy for B" })
  })

  test("removing the active account returns the editor to Original", () => {
    expect(
      reconcileActiveCopyTarget(
        new Set(["accountA", "accountB"]),
        { accountA: "Copy for A" },
        "accountC",
      ),
    ).toBe("shared")
  })

  test("a temporarily blank override stays visible for validation", () => {
    expect(
      reconcileActiveCopyTarget(new Set(["accountA"]), { accountA: "" }, "shared"),
    ).toBe("accountA")
  })

  test("one account with an uninitialised overrides map falls back to Original", () => {
    expect(
      reconcileActiveCopyTarget(
        new Set(["accountA"]),
        undefined as unknown as Record<string, string>,
        "shared",
      ),
    ).toBe("shared")
    expect(
      reconcileActiveCopyTarget(
        new Set(["accountA"]),
        null as unknown as Record<string, string>,
        "shared",
      ),
    ).toBe("shared")
  })

  test("no delivery accounts returns the editor to Original", () => {
    expect(
      reconcileActiveCopyTarget(new Set(), { accountA: "Copy for A" }, "accountA"),
    ).toBe("shared")
  })

  test("asking for the Original on a one-account post is not undone on the next render", () => {
    // Without the pin the pull back to the account version wins immediately, so
    // "Edit original" would look broken.
    expect(
      reconcileActiveCopyTarget(
        new Set(["accountA"]),
        { accountA: "Copy for A" },
        "shared",
        true,
      ),
    ).toBe("shared")
  })

  test("a thread-only version counts as a version", () => {
    // A per-account THREAD version is written to partsOverrides alone. Reading
    // only the text overrides made the editor snap back to Original on every
    // render, so the notice's "Show @handle's version" button did nothing.
    expect(
      reconcileActiveCopyTarget(new Set(["accountA"]), new Set(["accountA"]), "shared"),
    ).toBe("accountA")
    expect(
      reconcileActiveCopyTarget(new Set(["accountA"]), new Set(["accountB"]), "accountB"),
    ).toBe("shared")
    expect(
      reconcileActiveCopyTarget(new Set(["accountA"]), new Set(["accountA"]), "shared", true),
    ).toBe("shared")
  })

  test("the pin only affects the single-account case", () => {
    expect(
      reconcileActiveCopyTarget(
        new Set(["accountA", "accountB"]),
        { accountA: "Copy for A" },
        "accountA",
        true,
      ),
    ).toBe("accountA")
  })
})
