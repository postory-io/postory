/**
 * The chat composer's setup controls: the account stack, the format, model and
 * image pills, Skills and the elements, in the row that scrolls; Send stays outside it.
 */
import { useState } from "react"
import { http, HttpResponse } from "msw"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { ChatInput } from "@/components/chat/ChatInput"
import { useChatAttachments } from "@/components/chat/attachments/useChatAttachments"
import { useComposerImageSettings } from "@/components/chat/imageMode/useComposerImageSettings"
import { resetAiImageModelsCache } from "@/components/media/useAiImageModels"
import { useChatInputState } from "@/hooks/useChatInputState"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { networksCatalog } from "@/test/factories/networks"
import { makeUser } from "@/test/factories/user"
import { api } from "@/test/msw/base"
import { server } from "@/test/msw/server"
import { screen } from "@/test/render"
import { renderWith } from "@/test/render/providers"

vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => ({ isReadOnly: false, planFirst: () => false }) }))
vi.mock("@/services/aiImages", () => ({
  MATCH_ASPECT: "match",
  getAiImageModels: vi.fn(async () => ({
    models: [
      { id: "google/gemini-nano-banana-3", label: "Nano Banana 3", price_credits: 14, price_credits_with_photos: 16, max_references: 3, match_aspects: [],
        default_resolution: "1K", resolutions: [{ id: "1K", side: 1024, price_credits: 14, price_credits_with_photos: 16 }] },
    ],
    default_model: "google/gemini-nano-banana-3", aspects: ["1:1", "4:5", "16:9"], match_aspects: [], prompt_max: 2000,
  })),
}))

/** Every setup control of the chat composer, by its test id. */
const SETUP_CONTROL_TESTIDS = [
  "composer-format-row", "composer-format-pill", "composer-model-pill", "chat-image-mode", "composer-skills",
]

const SKILL = {
  id: "s-hook", slug: "hook-first", name: "Hook first", kind: "general", description: "Hooks.", instructions: "do it",
  always: false, is_default: false, enabled: true, order: 0, last_used_at: null,
  created_at: "2026-11-22T08:00:00Z", updated_at: "2026-11-22T08:00:00Z",
}

function Composer() {
  const state = useChatInputState({ scope: "posts" })
  const [value, onValueChange] = useState("")
  const attachments = useChatAttachments({ enabled: true })
  const imageSettings = useComposerImageSettings({ source: "composer_start" })
  return (
    <ChatInput {...state} value={value} onValueChange={onValueChange} onSubmit={vi.fn()} attachments={attachments} imageSettings={imageSettings} />
  )
}

beforeEach(() => {
  setNetworksCatalog(networksCatalog())
  resetAiImageModelsCache()
  server.use(
    http.get(api("/api/accounts"), () => HttpResponse.json({ connectors: [] })),
    http.get(api("/api/skills"), () => HttpResponse.json({ skills: [SKILL], limit: 50 })),
  )
})

describe("the chat composer's setup controls", () => {
  it("render in the row that scrolls (the presets picker went with the presets)", async () => {
    renderWith(<Composer />, { auth: { user: makeUser() }, referenceData: true })
    for (const id of SETUP_CONTROL_TESTIDS) expect(await screen.findByTestId(id)).toBeInTheDocument()
    expect(screen.getByTestId("composer-tools")).toContainElement(screen.getByTestId("composer-skills"))
    expect(screen.getByTestId("composer-tools")).not.toContainElement(screen.getByTestId("chat-send"))
  })
})
