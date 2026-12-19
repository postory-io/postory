/**
 * X rejects a community post whose community_id is not the bare numeric id, so
 * the extraction step is the whole point of this control: users paste the URL
 * from the address bar. The rest mirrors TopicTagInput's edit lifecycle, which
 * matters because both controls overlay the same card header.
 */
import { describe, expect, test, vi } from "vitest"

import { fireEvent, renderWithProviders, screen, userEvent } from "@/test/render"

import { CommunityIdInput } from "./CommunityIdInput"

function renderInput(props: Partial<React.ComponentProps<typeof CommunityIdInput>> = {}) {
  const onChange = vi.fn()
  const onBlur = vi.fn()
  const result = renderWithProviders(
    <CommunityIdInput value={null} onChange={onChange} onBlur={onBlur} {...props} />,
  )
  return { ...result, onChange, onBlur }
}

async function enterEditMode(name: RegExp | string) {
  const user = userEvent.setup()
  await user.click(screen.getByRole("button", { name }))
  return { user, input: screen.getByRole("textbox") }
}

describe("CommunityIdInput", () => {
  test("a pasted community URL commits as the bare numeric id the API expects", async () => {
    const { onChange } = renderInput()
    const { user, input } = await enterEditMode("+ Community")

    fireEvent.change(input, {
      target: { value: "https://x.com/i/communities/1234567890" },
    })
    await user.keyboard("{Enter}")

    expect(onChange).toHaveBeenCalledWith("1234567890")
  })

  test("a bare id is passed through untouched", async () => {
    const { onChange } = renderInput()
    const { user, input } = await enterEditMode("+ Community")

    await user.type(input, "1234567890")
    await user.keyboard("{Enter}")

    expect(onChange).toHaveBeenCalledWith("1234567890")
  })

  test("unrecognised text is kept (truncated) instead of being silently nulled", async () => {
    // Silently discarding it would leave the user staring at an empty field with
    // no idea their input was rejected.
    const { onChange } = renderInput()
    const { user, input } = await enterEditMode("+ Community")

    await user.type(input, "not-an-id")
    await user.keyboard("{Enter}")

    expect(onChange).toHaveBeenCalledWith("not-an-id")
  })

  test("input longer than 50 characters is truncated before it reaches the API", async () => {
    const { onChange } = renderInput()
    const { user, input } = await enterEditMode("+ Community")

    fireEvent.change(input, { target: { value: "z".repeat(80) } })
    await user.keyboard("{Enter}")

    expect(onChange.mock.calls[0][0]).toHaveLength(50)
  })

  test("clearing the field commits null, so the post stops targeting a community", async () => {
    const { onChange } = renderInput({ value: "1234567890" })
    const { user, input } = await enterEditMode("1234567890")

    await user.clear(input)
    await user.keyboard("{Enter}")

    expect(onChange).toHaveBeenCalledWith(null)
  })

  test("Escape cancels without committing", async () => {
    const { onChange, onBlur } = renderInput({ value: "1234567890" })
    const { user, input } = await enterEditMode("1234567890")

    await user.clear(input)
    await user.type(input, "999")
    await user.keyboard("{Escape}")

    expect(onChange).not.toHaveBeenCalled()
    expect(onBlur).not.toHaveBeenCalled()
    expect(screen.getByRole("button", { name: "1234567890" })).toBeInTheDocument()
  })

  test("the clear button removes the community in one action", async () => {
    const user = userEvent.setup()
    const { onChange, onBlur, container } = renderInput({ value: "1234567890" })

    await user.click(container.querySelectorAll("button")[1])

    expect(onChange).toHaveBeenCalledWith(null)
    expect(onBlur).toHaveBeenCalledWith(null)
  })

  test("when disabled, clicking does not open the editor", async () => {
    const user = userEvent.setup()
    renderInput({ value: "1234567890", disabled: true })

    await user.click(screen.getByRole("button", { name: "1234567890" }))

    expect(screen.queryByRole("textbox")).toBeNull()
  })

  test("an external value change while editing does not clobber the draft", async () => {
    const { rerender } = renderInput({ value: "1234567890" })
    const { user, input } = await enterEditMode("1234567890")

    await user.clear(input)
    await user.type(input, "555")

    rerender(<CommunityIdInput value="9999999999" onChange={vi.fn()} />)

    expect(screen.getByRole("textbox")).toHaveValue("555")
  })
})
