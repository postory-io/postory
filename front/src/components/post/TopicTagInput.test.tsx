/**
 * The topic tag is persisted on the post and used downstream by the calendar and
 * the assistant, so the sanitiser is a data contract, not a cosmetic filter: `.`
 * and `&` break the tag routes. The other half of this file is the edit/commit
 * lifecycle — Escape must be a true cancel, and an external update must not
 * overwrite what the user is mid-way through typing.
 */
import { describe, expect, test, vi } from "vitest"

import { fireEvent, renderWithProviders, screen, userEvent } from "@/test/render"

import { TopicTagInput } from "./TopicTagInput"

function renderInput(props: Partial<React.ComponentProps<typeof TopicTagInput>> = {}) {
  const onChange = vi.fn()
  const onBlur = vi.fn()
  const result = renderWithProviders(
    <TopicTagInput value={null} onChange={onChange} onBlur={onBlur} {...props} />,
  )
  return { ...result, onChange, onBlur }
}

async function enterEditMode(name: RegExp | string) {
  const user = userEvent.setup()
  await user.click(screen.getByRole("button", { name }))
  return { user, input: screen.getByRole("textbox") }
}

describe("TopicTagInput", () => {
  test("with no topic set it offers a placeholder the user can click into", () => {
    renderInput({ value: null })

    expect(screen.getByRole("button", { name: "Add a topic" })).toBeInTheDocument()
    expect(screen.queryByRole("textbox")).toBeNull()
  })

  test("characters that break the tag routes are stripped as the user types", async () => {
    renderInput()
    const { input } = await enterEditMode("Add a topic")

    fireEvent.change(input, { target: { value: "a.b&c" } })

    expect(input).toHaveValue("abc")
  })

  test("the draft is capped at 50 characters even when text is pasted past the native maxLength", async () => {
    renderInput()
    const { input } = await enterEditMode("Add a topic")

    fireEvent.change(input, { target: { value: "x".repeat(60) } })

    expect((input as HTMLInputElement).value).toHaveLength(50)
  })

  test("Enter commits the trimmed topic and leaves edit mode", async () => {
    const { onChange, onBlur } = renderInput()
    const { user, input } = await enterEditMode("Add a topic")

    await user.type(input, "  launch week  ")
    await user.keyboard("{Enter}")

    expect(onChange).toHaveBeenCalledWith("launch week")
    expect(onBlur).toHaveBeenCalledWith("launch week")
    expect(screen.queryByRole("textbox")).toBeNull()
  })

  test("a whitespace-only topic commits as null rather than an invisible tag", async () => {
    const { onChange } = renderInput()
    const { user, input } = await enterEditMode("Add a topic")

    await user.type(input, "   ")
    await user.keyboard("{Enter}")

    expect(onChange).toHaveBeenCalledWith(null)
  })

  test("Escape is a true cancel: the draft reverts and nothing is committed", async () => {
    const { onChange, onBlur } = renderInput({ value: "launch" })
    const { user, input } = await enterEditMode("launch")

    await user.clear(input)
    await user.type(input, "typo")
    await user.keyboard("{Escape}")

    expect(onChange).not.toHaveBeenCalled()
    expect(onBlur).not.toHaveBeenCalled()
    expect(screen.getByRole("button", { name: "launch" })).toBeInTheDocument()
  })

  test("the clear button removes the topic in one action", async () => {
    const user = userEvent.setup()
    const { onChange, onBlur, container } = renderInput({ value: "launch" })

    const clear = container.querySelectorAll("button")[1]
    await user.click(clear)

    expect(onChange).toHaveBeenCalledWith(null)
    expect(onBlur).toHaveBeenCalledWith(null)
  })

  test("when disabled, clicking the topic does not open the editor", async () => {
    const user = userEvent.setup()
    renderInput({ value: "launch", disabled: true })

    await user.click(screen.getByRole("button", { name: "launch" }))

    expect(screen.queryByRole("textbox")).toBeNull()
  })

  test("an external value change while editing does not clobber what the user typed", async () => {
    const { rerender } = renderInput({ value: "launch" })
    const { user, input } = await enterEditMode("launch")

    await user.clear(input)
    await user.type(input, "mine")

    // A sibling save round-trip pushes a new value down mid-edit.
    rerender(<TopicTagInput value="server value" onChange={vi.fn()} />)

    expect(screen.getByRole("textbox")).toHaveValue("mine")
  })
  test("× cancels the edit: the old topic stays, though the click blurs the input first", async () => {
    const { onChange } = renderInput({ value: "old" })
    const { user, input } = await enterEditMode("old")

    await user.clear(input)
    await user.type(input, "new")
    await user.click(screen.getByRole("button", { name: "Cancel topic edit" }))

    expect(onChange).not.toHaveBeenCalled()
    expect(screen.getByRole("button", { name: "old" })).toBeInTheDocument()
  })

  test("✓ saves the draft and is named for a screen reader", async () => {
    const { onChange } = renderInput({ value: "old" })
    const { user, input } = await enterEditMode("old")

    await user.clear(input)
    await user.type(input, "new")
    await user.click(screen.getByRole("button", { name: "Save topic" }))

    expect(onChange).toHaveBeenCalledWith("new")
  })
})
