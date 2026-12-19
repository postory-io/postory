import { useRef, useState } from "react"
import { describe, expect, it, vi } from "vitest"

import { SkillTextarea } from "@/components/skills/InlineSkillText"
import { fireEvent, renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render"
import type { Element } from "@/types/elements"
import { ElementMenu } from "./ElementMenu"

const item: Element = {
  id: "kit", name: "Campaign", slug: "campaign", category: "brand", text: "Saved campaign instructions\nKeep this second line.",
  images: [
    { assetId: "image", url: "/saved.png", altText: "Saved logo", available: true, width: 512, height: 512 },
    { assetId: "video", url: "/saved.mp4", altText: "Saved clip", available: true, width: 1280, height: 720, mediaType: "video" },
    { assetId: "gone", url: null, altText: null, available: false, width: null, height: null },
  ],
  order: 0, lastUsedAt: null, createdAt: "2026-12-04T00:00:00Z", updatedAt: "2026-12-04T00:00:00Z", voice: null, locations: [], props: [], characters: [],
}

function Field({ preview = true, value = "Use @campaign now", onKeyDown = vi.fn() }: {
  preview?: boolean; value?: string; onKeyDown?: React.KeyboardEventHandler<HTMLTextAreaElement>
}) {
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  return <SkillTextarea textareaRef={textareaRef} value={value} onChange={() => {}} onKeyDown={onKeyDown}
    elementSlugs={new Set([item.slug])} elementItems={preview ? [item] : undefined} />
}

function Composer() {
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const [value, setValue] = useState("")
  return <>
    <SkillTextarea textareaRef={textareaRef} value={value} onChange={(event) => setValue(event.target.value)}
      elementSlugs={new Set([item.slug])} elementItems={[item]} />
    <ElementMenu textareaRef={textareaRef} items={[item]} chosenIds={[]} onTextChange={setValue} />
  </>
}

describe("composer Elements preview", () => {
  it("keeps autocomplete as the only popup while typing, then previews after Escape", async () => {
    renderWithProviders(<Composer />)
    const field = screen.getByRole("textbox")
    await userEvent.type(field, "@campaign")
    expect(await screen.findByTestId("element-menu")).toBeVisible()
    const token = screen.getByRole("button", { name: /^Preview Campaign$/ })
    const rect = new DOMRect(100, 100, 100, 24)
    vi.spyOn(token, "getClientRects").mockReturnValue(Object.assign([rect], { item: () => rect }))
    fireEvent.pointerMove(field, { clientX: 120, clientY: 110 })
    expect(screen.queryByRole("dialog")).toBeNull()
    await userEvent.keyboard("{Escape}")
    await waitFor(() => expect(screen.queryByTestId("element-menu")).toBeNull())
    fireEvent.pointerMove(field, { clientX: 120, clientY: 110 })
    expect(await screen.findByRole("dialog", { name: /^Campaign$/ })).toBeVisible()
    // Re-entering a query also closes an existing hover preview.
    await userEvent.click(field)
    await userEvent.keyboard("{End}x{Backspace}")
    expect(await screen.findByTestId("element-menu")).toBeVisible()
    expect(screen.queryByRole("dialog")).toBeNull()
  })

  it("opens saved text and media by keyboard, without changing or submitting the composer", async () => {
    const key = vi.fn()
    renderWithProviders(<Field onKeyDown={key} />)
    await userEvent.tab()
    const token = screen.getByRole("button", { name: /^Preview Campaign$/ })
    expect(token).toHaveFocus()
    const popup = await screen.findByRole("dialog", { name: /^Campaign$/ })
    expect(within(popup).getByText(/Saved campaign instructions/)).toHaveTextContent("Saved campaign instructions Keep this second line.")
    expect(within(popup).getByRole("img", { name: "Saved logo" })).toHaveAttribute("src", "/saved.png")
    expect(within(popup).getByLabelText("Saved clip")).toHaveAttribute("src", "/saved.mp4")
    expect(within(popup).getByRole("button", { name: "Play video" })).toBeVisible()
    expect(within(popup).getByRole("img", { name: "File deleted from Media" })).toBeVisible()
    await userEvent.keyboard("{Enter}{Escape}")
    expect(key).not.toHaveBeenCalled()
    expect(screen.queryByRole("dialog")).toBeNull()
    expect(token).toHaveFocus()
    expect(screen.getByRole("textbox")).toHaveValue("Use @campaign now")
  })

  it("its Edit opens the element's own form", async () => {
    renderWithProviders(<Field />)
    await userEvent.tab()
    const popup = await screen.findByRole("dialog", { name: /^Campaign$/ })
    await userEvent.click(within(popup).getByTestId("element-preview-edit"))
    const form = await screen.findByTestId("element-form")
    expect(within(form).getByTestId("element-name")).toHaveValue("Campaign")
    expect(screen.queryByTestId("element-preview-edit")).toBeNull()
  })

  it("leaves other instruction fields without preview controls and dismisses a changed token", async () => {
    const { rerender } = renderWithProviders(<Field preview={false} />)
    expect(screen.queryByRole("button")).toBeNull()
    rerender(<Field />)
    await userEvent.tab()
    await screen.findByRole("dialog")
    rerender(<Field value="Use @unknown now" />)
    expect(screen.queryByRole("dialog")).toBeNull()
    expect(screen.queryByRole("button")).toBeNull()
  })

  it("scrolls native editing with a keyboard-focused mirror token and preserves its preview", async () => {
    renderWithProviders(<Field value={"ordinary line\n".repeat(25) + "@campaign done"} />)
    await userEvent.tab()
    const field = screen.getByRole<HTMLTextAreaElement>("textbox")
    const mirror = screen.getByTestId("skill-text-mirror")
    mirror.scrollTop = 142
    fireEvent.scroll(mirror)
    expect(field.scrollTop).toBe(142)
    fireEvent.scroll(field)
    expect(await screen.findByRole("dialog", { name: /^Campaign$/ })).toBeVisible()
    expect(screen.getByRole("button", { name: /^Preview Campaign$/ })).toHaveFocus()
    // A user scroll in the textarea still dismisses the preview.
    field.scrollTop = 80
    fireEvent.scroll(field)
    expect(mirror.scrollTop).toBe(80)
    fireEvent.scroll(mirror)
    expect(screen.queryByRole("dialog")).toBeNull()
  })
})
