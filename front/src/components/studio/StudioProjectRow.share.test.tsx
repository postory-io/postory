import { http, HttpResponse } from "msw"
import { expect, it, vi } from "vitest"
import { api } from "@/test/msw/base"
import { server } from "@/test/msw/server"
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render"
import type { StudioProjectSummary } from "@/types/studio"
import { ProjectRow } from "./StudioProjectRow"

vi.mock("@/contexts/ProcessingSessionContext", () => ({
  useProcessingSession: () => ({ processingSessionIds: new Set() }),
}))

const project: StudioProjectSummary = {
  id: "chat-1", kind: "ai", title: "Tea launch", preview: null, accounts: [], activityState: "idle",
  createdAt: "2026-12-12T00:00:00Z", updatedAt: "2026-12-12T00:00:00Z",
} as unknown as StudioProjectSummary
const row = (fields: Partial<StudioProjectSummary> = {}) =>
  <ProjectRow project={{ ...project, ...fields }} state={{} as never} onNavigate={() => {}} />

it("marks a public chat, and only a public one", () => {
  const view = renderWithProviders(row())
  expect(screen.queryByTestId("chat-row-public")).not.toBeInTheDocument()
  view.rerender(row({ isPublic: true }))
  expect(screen.getByRole("img", { name: "Public: anyone with the link can read it" })).toBeInTheDocument()
})

it("asks for a chat's link only when its Share opens", async () => {
  const asked = vi.fn()
  server.use(http.get(api("/api/sessions/chat-1/share-link"), () => { asked(); return HttpResponse.json({ link: null }) }))
  renderWithProviders(row())
  expect(asked).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole("button", { name: "Chat actions for Tea launch" }))
  await userEvent.click(screen.getByRole("menuitem", { name: "Share" }))
  await waitFor(() => expect(asked).toHaveBeenCalledTimes(1))
})
