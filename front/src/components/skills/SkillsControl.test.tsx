/** The composer's Skills control and its gallery (its own control since). */
import { fireEvent } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { describe, expect, it, vi } from "vitest"

import { IsMobileOverrideProvider } from "@/hooks/useIsMobile"
import { SKILLS_CHANGED_EVENT } from "@/hooks/useSkills"
import { captureRequests } from "@/test/msw/record"
import { api } from "@/test/msw/base"
import { server } from "@/test/msw/server"
import { screen, userEvent, waitFor, within } from "@/test/render"
import { renderWith } from "@/test/render/providers"
import type { Skill } from "@/types/skill"

import { SkillsControl, type SkillPanelProps } from "./SkillsControl"

const skill = (id: string, name: string, description: string, rest: Partial<Skill> = {}) => ({
  id, name, slug: id, description, instructions: "do it", kind: "general", always: false, isDefault: false, enabled: true,
  order: 0, lastUsedAt: null, createdAt: "", updatedAt: "", ...rest,
} as Skill)
const SKILLS = [
  skill("viral-post", "Viral post", "A stronger opening", { isDefault: true }),
  skill("s2", "No AI-isms", ""),
  skill("s3", "Quote card", "Makes an image with a quote", { kind: "image" }),
]

function mount(props: Partial<SkillPanelProps> = {}, room = true) {
  const onToggle = vi.fn(() => room)
  renderWith(<SkillsControl skills={SKILLS} isLoading={false} chosenIds={[]} onToggle={onToggle} {...props} />, { auth: true })
  return { onToggle }
}
const open = async () => {
  const user = userEvent.setup()
  await user.click(screen.getByTestId("composer-skills"))
  return { user, gallery: await screen.findByTestId("skills-gallery") }
}
const cards = () => screen.queryAllByTestId("skill-tile").map((tile) => tile.querySelector("[data-pick]")?.getAttribute("aria-label"))

describe("SkillsControl", () => {
  it("is labelled, and counts the skills on the message", () => {
    mount({ chosenIds: ["s2", "s3"] })
    expect(screen.getByTestId("composer-skills")).toHaveTextContent("Skills2")
    expect(screen.getByTestId("composer-skills")).toHaveAccessibleName("Skills: 2 on")
    // The count alone says it: no colour.
    expect(screen.getByTestId("composer-skills").className).not.toContain("spot")
  })

  it("opens on every skill with the search focused: a card's plus toggles and the gallery stays, Done gives the focus back", async () => {
    const { onToggle } = mount({ chosenIds: ["s2"] })
    expect(screen.getByTestId("composer-skills")).toHaveAccessibleName("Skills: 1 on")
    const { user } = await open()
    expect(screen.getByRole("searchbox", { name: "Search skills" })).toHaveFocus()
    expect(cards()).toEqual(["Viral post, General", "No AI-isms, General", "Quote card, Image"])
    expect(screen.getByRole("checkbox", { name: "Add No AI-isms" })).toBeChecked()
    expect(screen.getByRole("button", { name: /^Viral post/ })).toHaveAccessibleDescription("A stronger opening")
    await user.click(screen.getByRole("checkbox", { name: "Add Viral post" }))
    expect(onToggle).toHaveBeenCalledWith(SKILLS[0])
    expect(screen.getByTestId("skills-gallery")).toBeInTheDocument()
    expect(screen.getByTestId("skills-gallery-count")).toHaveTextContent("1 of 5 picked")
    await user.click(screen.getByRole("button", { name: "Take off No AI-isms" }))
    expect(onToggle).toHaveBeenLastCalledWith(SKILLS[1])
    expect(screen.getByRole("searchbox", { name: "Search skills" })).toHaveFocus()
    expect(screen.getByRole("link", { name: "Manage skills" })).toHaveAttribute("href", "/settings/skills")
    await user.click(screen.getByTestId("skills-gallery-done"))
    await waitFor(() => expect(screen.queryByTestId("skills-gallery")).toBeNull())
    expect(screen.getByTestId("composer-skills")).toHaveFocus()
  })

  it("a click on a card adds that skill and closes; one already on stays on", async () => {
    const { onToggle } = mount({ chosenIds: ["s2"] })
    const { user } = await open()
    await user.click(screen.getByRole("button", { name: /^Viral post/ }))
    expect(onToggle).toHaveBeenCalledExactlyOnceWith(SKILLS[0])
    await waitFor(() => expect(screen.queryByTestId("skills-gallery")).toBeNull())
    await user.click(screen.getByTestId("composer-skills"))
    await user.click(await screen.findByRole("button", { name: /^No AI-isms/ }))
    expect(onToggle).toHaveBeenCalledOnce()
    await waitFor(() => expect(screen.queryByTestId("skills-gallery")).toBeNull())
  })

  it("stays open when there is no room for the picked skill", async () => {
    const { onToggle } = mount({}, false)
    const { user } = await open()
    await user.click(screen.getByRole("button", { name: /^Viral post/ }))
    expect(onToggle).toHaveBeenCalledOnce()
    expect(screen.getByTestId("skills-gallery")).toBeInTheDocument()
  })

  it("is one card in the Tab order, moved by arrows; its plus toggles by Space", async () => {
    const { onToggle } = mount()
    const { user } = await open()
    const boxes = screen.getAllByTestId("skill-tile").map((tile) => tile.querySelector<HTMLButtonElement>("[data-pick]")!)
    expect(boxes.map((box) => box.tabIndex)).toEqual([0, -1, -1])
    boxes[0].focus()
    await user.keyboard("{ArrowRight}")
    expect(boxes[1]).toHaveFocus()
    await user.keyboard("{End}")
    expect(boxes[2]).toHaveFocus()
    await user.tab()
    expect(screen.getByRole("checkbox", { name: "Add Quote card" })).toHaveFocus()
    await user.keyboard(" ")
    expect(onToggle).toHaveBeenCalledWith(SKILLS[2])
    expect(screen.getByTestId("skills-gallery")).toBeInTheDocument()
  })

  it("searches by name or description and filters by kind, Video always", async () => {
    mount({ skills: [...SKILLS, skill("s4", "Promo clip", "", { kind: "video" })] })
    const { user } = await open()
    const kinds = screen.getByTestId("skills-gallery-kinds")
    expect(within(kinds).getAllByRole("radio").map((radio) => radio.textContent)).toEqual(["All", "General", "Image", "Video"])
    const search = screen.getByRole("searchbox", { name: "Search skills" })
    await user.type(search, "IMAGE")
    expect(cards()).toEqual(["Quote card, Image"])
    await user.clear(search)
    await user.click(within(kinds).getByRole("radio", { name: "Image" }))
    expect(cards()).toEqual(["Quote card, Image"])
    await user.type(search, "zzz")
    expect(cards()).toEqual([])
    expect(screen.getByTestId("skill-search-empty")).toHaveTextContent("No skills match “zzz”")
    // Escape clears the search first; the gallery stays open.
    await user.keyboard("{Escape}")
    expect(search).toHaveValue("")
    expect(screen.getByTestId("skills-gallery")).toBeInTheDocument()
    await user.click(within(kinds).getByRole("radio", { name: "All" }))
    expect(cards()).toHaveLength(4)
  })

  it("a default has its cover, the user's own one drawn from its name, and a picture that fails falls back", async () => {
    mount({ skills: [...SKILLS, skill("s5", "Mine", "", { coverUrl: "https://media.test/c.webp" })] })
    await open()
    const covers = screen.getAllByTestId("skill-cover")
    expect(covers[0].querySelector("img")?.getAttribute("src")).toContain("viral-post.webp")
    expect(covers[1].querySelector("img")).toBeNull()
    expect(covers[1]).toHaveTextContent("N")
    expect(covers[3].querySelector("img")).toHaveAttribute("src", "https://media.test/c.webp")
    fireEvent.error(covers[3].querySelector("img")!)
    expect(covers[3].querySelector("img")).toBeNull()
    expect(covers[3]).toHaveTextContent("M")
  })

  it("makes and edits a skill over the gallery, and tells every list of skills", async () => {
    const requests = captureRequests()
    server.use(http.put(api("/api/skills/:id"), async ({ request }) => HttpResponse.json({ ...(await request.json() as object), id: "s2" })))
    const changed = vi.fn()
    window.addEventListener(SKILLS_CHANGED_EVENT, changed)
    mount()
    const { user } = await open()
    await user.click(screen.getByRole("button", { name: "Edit skill No AI-isms" }))
    const form = await screen.findByTestId("skill-form")
    expect(within(form).getByRole("textbox", { name: "Name" })).toHaveValue("No AI-isms")
    await user.type(within(form).getByRole("textbox", { name: "Name" }), " v2")
    await user.click(within(form).getByRole("button", { name: /^Save/ }))
    await waitFor(() => expect(screen.queryByTestId("skill-form")).toBeNull())
    expect((await requests.matching("/api/skills"))[0].jsonBody).toMatchObject({ name: "No AI-isms v2" })
    expect(changed).toHaveBeenCalled()
    expect(screen.getByTestId("skills-gallery")).toBeInTheDocument()
    window.removeEventListener(SKILLS_CHANGED_EVENT, changed)
    await user.click(screen.getByTestId("skills-gallery-new"))
    expect(await screen.findByRole("heading", { name: "New skill" })).toBeInTheDocument()
  })

  it("tells an empty list, one still loading and a failed read apart", async () => {
    mount({ skills: [] })
    const { user } = await open()
    expect(screen.getByTestId("skills-gallery-empty")).toHaveTextContent("No skills yet")
    expect(screen.getByTestId("skills-gallery-new")).toBeInTheDocument()
    await user.click(screen.getByTestId("skills-gallery-done"))
  })

  it("says nothing of none while it loads", async () => {
    mount({ skills: [], isLoading: true })
    const { gallery } = await open()
    expect(gallery).not.toHaveTextContent("No skills yet")
  })

  it("a failed read offers Retry", async () => {
    const onRetry = vi.fn()
    mount({ skills: [], failed: true, onRetry })
    const { user, gallery } = await open()
    expect(gallery).toHaveTextContent("Couldn’t load your skills")
    expect(gallery).not.toHaveTextContent("No skills yet")
    await user.click(screen.getByRole("button", { name: "Retry" }))
    expect(onRetry).toHaveBeenCalledOnce()
  })

  it("opens as a sheet on a phone", async () => {
    renderWith(
      <IsMobileOverrideProvider value><SkillsControl skills={SKILLS} isLoading={false} chosenIds={[]} onToggle={() => true} /></IsMobileOverrideProvider>,
      { auth: true },
    )
    const { gallery } = await open()
    expect(gallery).toHaveAttribute("data-variant", "drawer")
  })
})
