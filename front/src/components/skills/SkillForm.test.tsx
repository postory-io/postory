import { describe, expect, it, vi } from "vitest"

import { ApiError } from "@/services/api"
import { makeUser } from "@/test/factories/user"
import { elementsHandlers } from "@/test/msw/handlers/account"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render"
import { renderWith } from "@/test/render/providers"

import { SkillForm } from "./SkillForm"

/** QA S6: an ID-shaped command's 422 is said on the command field. */
describe("SkillForm", () => {
  it("says an ID-shaped command's refusal on the command field", async () => {
    const user = userEvent.setup()
    const detail = [{ loc: ["body", "slug"], msg: "Value error, slug must not look like an id", type: "value_error" }]
    const onSubmit = vi.fn().mockRejectedValue(new ApiError(422, "slug must not look like an id", {
      endpoint: "/api/skills", method: "POST", body: { detail },
    }))
    renderWithProviders(<SkillForm open onOpenChange={vi.fn()} skill={null} onSubmit={onSubmit} />)
    await user.type(screen.getByTestId("skill-name"), "Hex")
    await user.clear(screen.getByTestId("skill-slug"))
    await user.type(screen.getByTestId("skill-slug"), "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    await user.type(screen.getByTestId("skill-description"), "when")
    await user.type(screen.getByTestId("skill-instructions"), "do")
    await user.click(screen.getByTestId("skill-save"))
    expect(await screen.findByText("This command looks like an ID. Pick another.")).toBeInTheDocument()
    expect(screen.getByTestId("skill-slug")).toHaveAttribute("aria-invalid", "true")
    expect(screen.queryByText(/Couldn’t create the skill/)).toBeNull()
  })

  /** Elements are named in a skill's instructions as in a chat. */
  it("picks an element by $ in the instructions, in colour, saved as typed", async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    server.use(...elementsHandlers({ items: [{
      id: "b1", slug: "brand-name", name: "Brand name", text: "Postory", images: [], order: 0, last_used_at: null,
      created_at: "2026-11-30T08:00:00Z", updated_at: "2026-11-30T08:00:00Z",
    }] }))
    renderWith(<SkillForm open onOpenChange={vi.fn()} skill={null} onSubmit={onSubmit} />, { auth: { user: makeUser() } })
    await user.type(screen.getByTestId("skill-name"), "Sign off")
    const box = screen.getByTestId("skill-instructions")
    await user.type(box, "End with @br")
    await waitFor(() => expect(screen.getByTestId("element-menu")).toBeInTheDocument())
    await user.keyboard("{Tab}")
    expect(box).toHaveValue("End with @brand-name ")
    expect(screen.getByTestId("skill-text-mirror")).toHaveTextContent("@brand-name")
    await user.click(screen.getByTestId("skill-save"))
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ instructions: "End with @brand-name" }))
  })

  /** No "Always" switch; the form never sends it, so a skill keeps its own. Disable is one button. */
  it("offers no Always switch, and disables and enables a skill by one button", async () => {
    const user = userEvent.setup()
    const onSetEnabled = vi.fn().mockResolvedValue(undefined)
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    const skill = {
      id: "s-style", name: "Writing style", slug: "writing-style", description: "Style", instructions: "Short.",
      kind: "general" as const, autoApply: true, always: true, isDefault: true, enabled: true, order: 0,
      lastUsedAt: null, createdAt: "2026-11-29T00:00:00Z", updatedAt: "2026-11-29T00:00:00Z",
    }
    renderWithProviders(<SkillForm open onOpenChange={vi.fn()} skill={skill} onSubmit={onSubmit} onSetEnabled={onSetEnabled} />)
    expect(screen.queryByTestId("skill-always-toggle")).toBeNull()

    const button = screen.getByTestId("skill-form-enabled")
    expect(button).toHaveTextContent("Disable skill")
    await user.click(button)
    expect(onSetEnabled).toHaveBeenLastCalledWith(false)
    expect(button).toHaveTextContent("Enable skill")
    expect(screen.getByText(/^Disabled:/)).toBeInTheDocument()
    await user.click(button)
    expect(onSetEnabled).toHaveBeenLastCalledWith(true)

    await user.click(screen.getByTestId("skill-save"))
    expect(onSubmit.mock.lastCall![0]).not.toHaveProperty("always")
  })

  /** "Use automatically" is on by default; off, the skill runs only by its /command. */
  it("saves a new skill used automatically by default, and only by its command once switched off", async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderWithProviders(<SkillForm open onOpenChange={vi.fn()} skill={null} onSubmit={onSubmit} />)
    const auto = screen.getByTestId("skill-auto-toggle")
    expect(auto).toHaveAttribute("data-state", "checked")
    expect(screen.getByTestId("skill-auto-help")).toBeInTheDocument()

    await user.type(screen.getByTestId("skill-name"), "Bare")
    await user.type(screen.getByTestId("skill-instructions"), "do")
    await user.click(auto)
    await user.click(screen.getByTestId("skill-save"))
    expect(onSubmit).toHaveBeenLastCalledWith(expect.objectContaining({ autoApply: false }))
  })

  /** The formatter finds Fix & Format by its command, so it is read-only. */
  it("keeps a default skill's command read-only and saves it as it is", async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    const skill = {
      id: "s-default", name: "Fix & Format", slug: "fix-format", description: "Fix and format",
      instructions: "Fix typos.", kind: "general" as const, autoApply: true, always: false, isDefault: true, enabled: true, order: 0,
      lastUsedAt: null, createdAt: "2026-11-29T00:00:00Z", updatedAt: "2026-11-29T00:00:00Z",
    }
    renderWithProviders(<SkillForm open onOpenChange={vi.fn()} skill={skill} onSubmit={onSubmit} />)
    const command = screen.getByTestId("skill-slug")
    expect(command).toHaveAttribute("readonly")
    expect(command).toHaveValue("fix-format")
    expect(screen.getByTestId("skill-slug-fixed")).toHaveTextContent(/^Default skills keep their command$/)
    await user.type(command, "-2")
    expect(command).toHaveValue("fix-format")

    await user.clear(screen.getByTestId("skill-instructions"))
    await user.type(screen.getByTestId("skill-instructions"), "Add emoji.")
    await user.click(screen.getByTestId("skill-save"))
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ slug: "fix-format", instructions: "Add emoji." }))
  })

  it("shows nothing read-only on a skill of the user's own", () => {
    renderWithProviders(<SkillForm open onOpenChange={vi.fn()} skill={null} onSubmit={vi.fn()} />)
    expect(screen.getByTestId("skill-slug")).not.toHaveAttribute("readonly")
    expect(screen.queryByTestId("skill-slug-fixed")).toBeNull()
  })
})
