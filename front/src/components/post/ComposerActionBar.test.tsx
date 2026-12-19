/**
 * The footer is the last thing between a draft and a live post. The cases
 * here are the ones where a wrong render costs the user something: a primary
 * that changes its word, an escape that discards queued uploads, a reason or
 * an issue the user can't see, an account with no plan that can still publish.
 */
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest"

import { setLimitErrorHandler } from "@/services/api"
import { makeLapsedUser, makeUser } from "@/test/factories/user"
import { renderWithAuth } from "@/test/render/auth"
import { screen, userEvent } from "@/test/render"
import type { SplitAction } from "./useComposerSplitActions"

import { ComposerActionBar } from "./ComposerActionBar"
import { hintOf } from "@/test/support/hint"

const DRAFT: SplitAction = { key: "draft", label: "Save draft", onSelect: vi.fn(), disabled: false }

function renderBar(
  props: Partial<React.ComponentProps<typeof ComposerActionBar>> = {},
  auth: Parameters<typeof renderWithAuth>[1] = {},
) {
  const onSaveDraft = vi.fn()
  const onPrimary = vi.fn()
  const onIssue = vi.fn()
  const onReconnect = vi.fn()
  const result = renderWithAuth(
    <ComposerActionBar
      isBusy={false}
      saveDraftLabel="Save draft"
      onSaveDraft={onSaveDraft}
      saveDraftDisabled={false}
      primaryLabel="Schedule"
      primaryDisabled={false}
      onPrimary={onPrimary}
      menuActions={[DRAFT]}
      issues={[]}
      onIssue={onIssue}
      onReconnect={onReconnect}
      {...props}
    />,
    { user: makeUser(), ...auth },
  )
  return { ...result, onSaveDraft, onPrimary, onIssue, onReconnect }
}

const menuTrigger = () => screen.getByRole("button", { name: "More ways to send" })

describe("ComposerActionBar", () => {
  test("the primary says what it does, once per click", async () => {
    const user = userEvent.setup()
    const { onPrimary } = renderBar()
    await user.click(screen.getByRole("button", { name: "Schedule" }))
    expect(onPrimary).toHaveBeenCalledTimes(1)
  })

  test("a disabled primary carries its reason, and a click does nothing", async () => {
    const user = userEvent.setup()
    const { onPrimary } = renderBar({ primaryDisabled: true, primaryReason: "Choose at least one channel above" })
    const primary = screen.getByRole("button", { name: "Schedule" })
    expect(primary).toBeDisabled()
    expect(primary).toHaveAccessibleDescription("Choose at least one channel above")
    expect(hintOf(primary)).toBe("Choose at least one channel above")
    await user.click(primary)
    expect(onPrimary).not.toHaveBeenCalled()
  })

  test("while a delivery is in flight the primary is busy and the escapes are locked", () => {
    renderBar({ isBusy: true })
    expect(screen.getByRole("button", { name: "Schedule" })).toHaveAttribute("aria-busy", "true")
    expect(screen.getByRole("button", { name: "Save draft" })).toBeDisabled()
    expect(menuTrigger()).toBeDisabled()
  })

  test("Save draft is withheld while media is still uploading, so queued files are not lost", () => {
    renderBar({ saveDraftDisabled: true, deliveryMediaStatus: "uploading" })
    expect(screen.getByRole("button", { name: "Save draft" })).toBeDisabled()
    expect(screen.getByRole("status")).toHaveTextContent("Uploading media…")
  })

  test("failed media is announced assertively — it blocks delivery and needs the user now", () => {
    renderBar({ deliveryMediaStatus: "error" })
    expect(screen.getByRole("alert")).toHaveTextContent("Fix failed media")
  })

  test("each menu action fires its own handler; a disabled one does nothing", async () => {
    const user = userEvent.setup()
    const publish = vi.fn()
    const queue = vi.fn()
    renderBar({
      menuActions: [
        { key: "publish", label: "Publish now…", onSelect: publish, disabled: false },
        { key: "queue", label: "Add to queue", onSelect: queue, disabled: true },
        DRAFT,
      ],
    })
    await user.click(menuTrigger())
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Publish now…", "Add to queue", "Save draft"])
    await user.click(screen.getByRole("menuitem", { name: "Add to queue" }))
    expect(queue).not.toHaveBeenCalled()
    // A disabled item leaves the menu open.
    await user.click(screen.getByRole("menuitem", { name: "Publish now…" }))
    expect(publish).toHaveBeenCalledTimes(1)
  })

  test("every issue is listed at once; a click sends the user to it, a reconnect has its own button", async () => {
    const user = userEvent.setup()
    const { onIssue, onReconnect } = renderBar({
      primaryDisabled: true,
      issues: [
        { key: "target:x1", message: "X @me: Part 1 is over the limit", focus: { kind: "part", target: "shared", part: 1 } },
        { key: "reconnect:b1", message: "Bluesky @me: Reconnect to auto-publish", focus: { kind: "channel", connectionId: "b1" }, reconnect: true },
      ],
    })
    await user.click(screen.getByRole("button", { name: "2 issues" }))
    const items = screen.getAllByTestId("composer-issue")
    expect(items.map((item) => item.textContent)).toEqual(["X @me: Part 1 is over the limit", "Bluesky @me: Reconnect to auto-publish"])
    await user.click(items[0])
    expect(onIssue).toHaveBeenCalledWith("target:x1")
    // The row's click closes the list, so its fix takes the focus.
    expect(screen.queryByTestId("composer-issues-list")).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: "2 issues" })).not.toHaveFocus()
    await user.click(screen.getByRole("button", { name: "2 issues" }))
    await user.click(screen.getByRole("button", { name: "Reconnect" }))
    expect(onReconnect).toHaveBeenCalledTimes(1)
  })

  // A footer "Cancel" read as cancelling the schedule and only
  // closed. The header's X closes; the post's Cancel schedule sits in the menu,
  // set apart, and stays open to a read-only account (it sends nothing).
  test("has no footer Cancel; Cancel schedule is the menu's last item, set apart, open to a lapsed account", async () => {
    const cancel = vi.fn()
    renderBar({
      menuActions: [DRAFT, { key: "cancel", label: "Cancel schedule", onSelect: cancel, disabled: false }],
    }, { user: makeLapsedUser() })
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull()
    const user = userEvent.setup()
    await user.click(menuTrigger())
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Save draft", "Cancel schedule"])
    expect(screen.getByRole("separator")).toBeInTheDocument()
    await user.click(screen.getByRole("menuitem", { name: "Cancel schedule" }))
    expect(cancel).toHaveBeenCalledTimes(1)
  })

  test("no badge while nothing is wrong", () => {
    renderBar()
    expect(screen.queryByTestId("composer-issues")).not.toBeInTheDocument()
  })

  describe("view mode (no trial, no plan)", () => {
    const limits: string[] = []
    beforeEach(() => {
      limits.length = 0
      setLimitErrorHandler((detail) => limits.push(detail.code))
    })
    afterEach(() => setLimitErrorHandler(null))

    test("the primary opens the plans instead of sending; drafts save", async () => {
      const user = userEvent.setup()
      const { onPrimary, onSaveDraft } = renderBar({}, { user: makeLapsedUser() })
      await user.click(screen.getByRole("button", { name: "Schedule" }))
      expect(limits).toEqual(["subscription_required"])
      expect(onPrimary).not.toHaveBeenCalled()
      await user.click(screen.getByRole("button", { name: "Save draft" }))
      expect(onSaveDraft).toHaveBeenCalledTimes(1)
      expect(limits).toHaveLength(1)
    })

    test("so do the menu's sends, whatever the channels would have said", async () => {
      const user = userEvent.setup()
      const queue = vi.fn()
      renderBar({
        primaryDisabled: true,
        primaryReason: "Choose at least one channel above",
        menuActions: [{ key: "queue", label: "Add to queue", onSelect: queue, disabled: true }, DRAFT],
      }, { user: makeLapsedUser() })
      await user.click(screen.getByRole("button", { name: "Schedule" }))
      await user.click(menuTrigger())
      await user.click(screen.getByRole("menuitem", { name: "Add to queue" }))
      expect(limits).toEqual(["subscription_required", "subscription_required"])
      expect(queue).not.toHaveBeenCalled()
    })
  })
})
