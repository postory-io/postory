import { describe, expect, it } from "vitest"
import { renderWithProviders } from "@/test/render"
import { GradientAiIcon } from "@/components/ui/gradient-ai-icon"

describe("GradientAiIcon", () => {
  it("each icon fills from its own green gradient, so two on a page never share an id", () => {
    const { container } = renderWithProviders(<><GradientAiIcon /><GradientAiIcon /></>)
    const ids = [...container.querySelectorAll("linearGradient")].map((g) => g.id)
    expect(new Set(ids).size).toBe(2)
    const fills = [...container.querySelectorAll("path")].map((p) => p.getAttribute("fill"))
    expect(fills).toEqual(ids.map((id) => `url(#${id})`))
    const stops = [...container.querySelectorAll("linearGradient")[0].querySelectorAll("stop")]
    expect(stops.map((s) => s.style.stopColor)).toEqual(["var(--spot)", "var(--spot-text)"])
  })
})
