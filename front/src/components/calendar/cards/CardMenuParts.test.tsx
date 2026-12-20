/** The calendar card's Open in chat and Copy link: which cards have them. */
import { expect, it, vi } from "vitest"
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/lib/copyText", () => ({ copyText: vi.fn(async () => {}) }))

import { copyText } from "@/lib/copyText"
import { act, fireEvent, renderWithProviders as render, screen } from "@/test/render"
import type { CalendarPostItem } from "@/types/calendar"
import { CardPostLinks } from "./CardMenuParts"

const item = (over: Partial<CalendarPostItem>) => ({ id: "r1", postId: "p1", status: "pending", ...over }) as CalendarPostItem

it.each<[string, Partial<CalendarPostItem>, boolean, boolean]>([
  ["draft", { postStatus: "draft" }, true, true],
  ["scheduled", {}, true, true],
  ["failed", { status: "failed" }, true, true],
  ["published", { status: "published" }, false, true],
  ["archived", { postStatus: "archived" }, false, false],
])("%s", (_, over, chat, link) => {
  render(<CardPostLinks item={item(over)} source="calendar_menu" />)
  expect(!!screen.queryByTestId("card-menu-open-in-chat")).toBe(chat)
  expect(!!screen.queryByTestId("card-menu-copy-link")).toBe(link)
})

it("copies the post's full address", async () => {
  render(<CardPostLinks item={item({})} source="calendar_menu" />)
  await act(async () => { fireEvent.click(screen.getByTestId("card-menu-copy-link")) })
  expect(copyText).toHaveBeenCalledWith(`${window.location.origin}/calendar?focus=p1`)
})
