import { renderHook, screen, waitFor, within } from "@testing-library/react"
import type { ReactNode } from "react"
import { createIntl } from "react-intl"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { useComposerVideoSettings } from "@/components/chat/videoMode/useComposerVideoSettings"
import { AuthContext } from "@/contexts/AuthContext"
import enMessages from "@/locales/en.json"
import { getAiVideoModels, type AiVideoModel, type AiVideoModels } from "@/services/aiVideos"
import { makeSubscriptionReferenceData } from "@/test/factories/reference"
import { makeUser } from "@/test/factories/user"
import { makeAuthValue, renderWith } from "@/test/render/providers"

import { aiVideoFailureText } from "./aiVideoText"
import { resetAiVideoModelsCache, useAiVideoGeneration } from "./useAiVideoGeneration"
import { VideoSettingsSections } from "./VideoChips"

vi.mock("@/services/aiVideos", async (original) => ({
  ...(await original<typeof import("@/services/aiVideos")>()), getAiVideoModels: vi.fn(),
}))

const base = {
  people_ok: false, confirm_first: false, takes_reference_video: false, max_reference_videos: 0, max_reference_seconds: 0,
  takes_reference_photos: false, max_reference_photos: 0, takes_reference_audio: false, max_reference_audios: 0,
  max_reference_audio_seconds: 0, frames: ["first_frame"], aspects: ["9:16", "16:9"], durations: [6], ui_durations: [6],
  resolutions: ["720p"], sizes: {}, sound: "always", defaults: { aspect: "9:16", duration: 6, resolution: "720p", sound: true },
  photo_extra: null, badges: [],
} as const

const lite = {
  ...base, id: "x-ai/grok-imagine-video-1.5-lite", label: "Grok Imagine Lite", summary: "Fastest and cheapest",
  prices: { "720p": { "9:16": { "6": { on: 20 } }, "16:9": { "6": { on: 20 } } } }, subscription: null,
} as unknown as AiVideoModel

/** `GET /api/videos/models`' subscription row: its provider, priced 0. */
const grokSub = {
  ...base, id: "grok-subscription-video", label: "Grok Imagine", summary: "On your subscription",
  prices: { "720p": { "9:16": { "6": { on: 0 } }, "16:9": { "6": { on: 0 } } } }, subscription: "grok",
} as unknown as AiVideoModel

const choice = { aspect: "9:16", duration: 6, resolution: "720p", sound: true }
const intl = createIntl({ locale: "en", messages: enMessages as Record<string, string> })

function picker(models: AiVideoModel[], states: Parameters<typeof makeSubscriptionReferenceData>[0], model: AiVideoModel | null, heldId: string | null = null) {
  const onModel = vi.fn()
  renderWith(
    <VideoSettingsSections part="models" models={models} model={model} heldId={heldId} choice={choice} onModel={onModel} onChoice={vi.fn()} />,
    { referenceData: { data: makeSubscriptionReferenceData(states) } },
  )
  return onModel
}

describe("the video model picker's subscription section", () => {



    it("is not selectable while logged out, says why with a Connect account button, and keeps a stored choice selected", async () => {
    picker([lite, grokSub], { grok: "logged_out" }, grokSub)
    const section = screen.getByTestId("ai-video-model-section-grok")
    const row = within(section).getByRole("radio", { name: /Grok Imagine/ })
    expect(row).toHaveAttribute("aria-checked", "true")
    expect(row).toBeDisabled()
    const note = await screen.findByTestId("model-section-status-grok", {}, { timeout: 5000 })
    expect(section).toContainElement(note)
    expect(note).toHaveTextContent("Not logged in.")
    expect(within(note).getByRole("button", { name: "Connect account: Grok subscription" })).toBeEnabled()
  })

  it("says nothing about the local AI before the subscriptions' states are read (a cold open)", () => {
    renderWith(
      <VideoSettingsSections part="models" models={[lite, grokSub]} model={lite} choice={choice} onModel={vi.fn()} onChoice={vi.fn()} />,
      { referenceData: { data: null } },
    )
    const section = screen.getByTestId("ai-video-model-section-grok")
    expect(within(section).getByRole("radio", { name: /Grok Imagine/ })).toBeDisabled()
    expect(screen.queryByTestId("model-section-status-grok")).toBeNull()
    expect(section).not.toHaveTextContent("isn't running")
  })

  it("holds a remembered choice whose provider is off: its section says so, never a paid model picked", () => {
    const onModel = picker([lite], {}, null, "grok-subscription-video")
    const section = screen.getByTestId("ai-video-model-section-grok")
    expect(within(section).getByText("Grok subscription")).toBeInTheDocument()
    expect(within(section).getByTestId("ai-video-model-held")).toHaveTextContent("Grok is off in Settings")
    expect(within(section).getByRole("radio", { name: /Grok video/ })).toHaveAttribute("aria-checked", "true")
    expect(onModel).not.toHaveBeenCalled()
  })
})


describe("the video catalogue cache", () => {
  const catalogue = (models: AiVideoModel[]): AiVideoModels =>
    ({ models, default_model: lite.id, default_aspect: "9:16", ui_durations: [6], prompt_max: 2000 }) as AiVideoModels

  beforeEach(() => {
    resetAiVideoModelsCache()
    vi.mocked(getAiVideoModels).mockReset()
    window.localStorage.clear()
  })

  it("reads the models again when a provider is switched", async () => {
    vi.mocked(getAiVideoModels).mockResolvedValueOnce(catalogue([lite, grokSub])).mockResolvedValueOnce(catalogue([lite]))
    let user = makeUser({ local_ai_available: true, local_subscriptions: { grok: true } })
    const wrapper = ({ children }: { children: ReactNode }) => <AuthContext.Provider value={makeAuthValue({ user })}>{children}</AuthContext.Provider>
    const view = renderHook(() => useAiVideoGeneration(true), { wrapper })
    await waitFor(() => expect(view.result.current.catalogue?.models).toHaveLength(2))
    user = { ...user, local_subscriptions: { grok: false } }
    view.rerender()
    expect(view.result.current.catalogue).toBeNull()
    await waitFor(() => expect(view.result.current.catalogue?.models).toHaveLength(1))
    expect(getAiVideoModels).toHaveBeenCalledTimes(2)
  })

  it("keeps the composer's remembered subscription pick when its provider is off, never the paid default", async () => {
    vi.mocked(getAiVideoModels).mockResolvedValue(catalogue([lite]))
    window.localStorage.setItem("postory.ai_video.composer", JSON.stringify({ model: "grok-subscription-video", aspect: "16:9", duration: 6, resolution: "720p", sound: true }))
    const view = renderHook(() => useComposerVideoSettings(true))
    await waitFor(() => expect(view.result.current.catalogue).not.toBeNull())
    await waitFor(() => expect(view.result.current.value?.model).toBe("grok-subscription-video"))
    expect(view.result.current.heldSubscription).toBe("grok-subscription-video")
    expect(view.result.current.model).toBeNull()
    expect(view.result.current.priceFor(false)).toBeNull()
    expect(view.result.current.choice?.aspect).toBe("16:9")
  })
})
