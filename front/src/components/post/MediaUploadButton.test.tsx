/**
 * A small button with two non-obvious contracts: it must hand the caller a real
 * Array (the composer spreads it), and it must clear the native input so the
 * user can re-pick the same file after a failed upload — an `<input type=file>`
 * fires no `change` when the value is unchanged.
 */
import { describe, expect, test, vi } from "vitest"

import { makeFile } from "@/test/fakes/files"
import { renderWithProviders, screen, userEvent } from "@/test/render"

import { MediaUploadButton } from "./MediaUploadButton"

function renderButton(props: Partial<React.ComponentProps<typeof MediaUploadButton>> = {}) {
  const onFiles = vi.fn()
  const result = renderWithProviders(
    <MediaUploadButton onFiles={onFiles} mediaCount={0} {...props} />,
  )
  const input = result.container.querySelector<HTMLInputElement>('input[type="file"]')!
  return { ...result, onFiles, input }
}

describe("MediaUploadButton", () => {
  test("under the per-part cap the button is usable and the badge counts what is attached", () => {
    renderButton({ mediaCount: 3, maxCount: 4 })

    expect(screen.getByRole("button")).toBeEnabled()
    expect(screen.getByText("3")).toBeInTheDocument()
  })

  test("at the cap the button is disabled — the platform would reject a fifth item", () => {
    renderButton({ mediaCount: 4, maxCount: 4 })

    expect(screen.getByRole("button")).toBeDisabled()
  })

  test("with nothing attached there is no badge to misread as a count of one", () => {
    renderButton({ mediaCount: 0 })

    expect(screen.queryByText("0")).toBeNull()
  })

  test("picked files arrive as an Array and the input resets so the same file can be re-picked", async () => {
    const user = userEvent.setup()
    const { onFiles, input } = renderButton()
    const files = [
      makeFile("a.png", "image/png"),
      makeFile("b.png", "image/png"),
    ]

    await user.upload(input, files)

    expect(onFiles).toHaveBeenCalledTimes(1)
    const passed = onFiles.mock.calls[0][0]
    expect(Array.isArray(passed)).toBe(true)
    expect(passed.map((f: File) => f.name)).toEqual(["a.png", "b.png"])
    expect(input.value).toBe("")
  })

  test("cancelling the picker does not fire an empty upload", async () => {
    const user = userEvent.setup()
    const { onFiles, input } = renderButton()

    await user.upload(input, [])

    expect(onFiles).not.toHaveBeenCalled()
  })

  test("onPickStart runs before the picker opens, so the parent can suspend blur teardown", async () => {
    const user = userEvent.setup()
    const order: string[] = []
    const onPickStart = vi.fn(() => order.push("pickStart"))
    const { container } = renderWithProviders(
      <MediaUploadButton onFiles={vi.fn()} mediaCount={0} onPickStart={onPickStart} />,
    )
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!
    input.addEventListener("click", () => order.push("inputClick"))

    await user.click(screen.getByRole("button"))

    expect(onPickStart).toHaveBeenCalledTimes(1)
    expect(order).toEqual(["pickStart", "inputClick"])
  })

  test("a disabled button still explains itself on hover — the span wrapper keeps the tooltip alive", async () => {
    const user = userEvent.setup()
    renderButton({
      disabled: true,
      mediaCount: 0,
      tooltip: "Threads ghost posts are text-only",
    })

    await user.hover(screen.getByRole("button"))

    expect(await screen.findByRole("tooltip")).toHaveTextContent(
      "Threads ghost posts are text-only",
    )
  })
})
