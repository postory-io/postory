/**
 * Create image / Create video: Home's composer in a window. Its Send starts a normal chat, as Home's
 * does: from the Media page it opens here; from the post editor in a new tab opened in the click, the first turn
 * handed to that tab and the post's text sent as the chat's source unless the user took it off.
 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { resetAiImageModelsCache } from "@/components/media/useAiImageModels"
import { makeUser } from "@/test/factories/user"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { subscriptionFixture } from "@/test/factories/billing"
import { server } from "@/test/msw/server"
import { renderWith } from "@/test/render/providers"
import { mockRouter } from "@/test/setup"

import { CreateInChatDialog } from "./CreateInChatDialog"
import type { CreateInChatRequest } from "./useCreateInChat"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.setConfig({ testTimeout: 30_000 })

const MODELS = {
  models: [{ id: "google/gemini-nano-banana-3", label: "Nano Banana 3", price_credits: 14, price_credits_with_photos: 16, max_references: 3, match_aspects: ["1:1"] }],
  default_model: "google/gemini-nano-banana-3", aspects: ["1:1", "4:5", "16:9"], match_aspects: ["1:1"], prompt_max: 2000,
}

function handlers() {
  return [
    http.get(api("/api/images/models"), () => HttpResponse.json(MODELS)),
    http.get(api("/api/videos/models"), () => HttpResponse.json({ default_aspect: "9:16", default_model: "x", models: [], upscalers: [], changers: [], prompt_max: 2000, ui_durations: [] })),
    http.get(api("/api/accounts"), () => HttpResponse.json({ connectors: [] })),
    http.get(api("/api/sessions/active-task"), () => HttpResponse.json({ sessions: [], limit: 3 })),
    http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-made" })),
  ]
}

function open(request: CreateInChatRequest, onStarted = vi.fn(), onOpenChange = vi.fn()) {
  renderWith(<CreateInChatDialog request={request} onOpenChange={onOpenChange} onStarted={onStarted} />, { auth: { user: makeUser() }, referenceData: true })
  return { onStarted, onOpenChange }
}

async function send(text?: string) {
  const input = await screen.findByTestId("chat-composer")
  if (text !== undefined) fireEvent.change(input, { target: { value: text } })
  fireEvent.click(await screen.findByTestId("chat-send"))
}

async function created(requests: ReturnType<typeof captureRequests>) {
  await waitFor(async () => expect((await requests.matching(/\/api\/sessions$/)).filter((r) => r.method === "POST")).toHaveLength(1))
  return (await requests.matching(/\/api\/sessions$/)).filter((r) => r.method === "POST")[0]
}

describe("Create image / Create video window", () => {
  beforeEach(() => {
    localStorage.clear()
    sessionStorage.clear()
    server.use(...handlers())
  })
  afterEach(() => {
    resetAiImageModelsCache()
    vi.restoreAllMocks()
  })

  it("from the Media page, starts a Home chat with its words and opens it here", async () => {
    open({ kind: "image", from: "media", action: "edit", text: "Change this image: " })
    // Send says where it goes; no separate line under it.
    expect(await screen.findByRole("button", { name: "Continue in chat" })).toHaveTextContent("Continue in chat")
    expect(screen.queryByTestId("create-in-chat-where")).toBeNull()
    const requests = captureRequests()
    await send("Change this image: make it night")
    const create = await created(requests)
    expect(create.jsonBody).toMatchObject({ message: "Change this image: make it night", studio_source: "agent" })
    expect(create.jsonBody).not.toHaveProperty("capture.kind", "post")
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-made"))
    expect(sessionStorage.getItem("pending_message_sess-made")).toBe("Change this image: make it night")
    // Until the chat page shows, the window says it is starting one (it sat blank for seconds).
    expect(screen.getByTestId("create-in-chat-starting")).toHaveTextContent("Starting a new chat…")
  })

  it("from a post, sends its text as the source and opens the chat in a new tab, the turn handed over", async () => {
    const tab = { location: { href: "about:blank" }, close: vi.fn(), opener: null as unknown }
    const openSpy = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window)
    const { onStarted } = open({ kind: "image", from: "post", action: "create", post: { text: "Spring sale starts Monday.", media: [] } })
    expect(await screen.findByTestId("create-in-chat-post-text")).toHaveTextContent("Spring sale starts Monday.")
    expect(screen.getByTestId("create-in-chat-where")).toHaveTextContent("Opens in a new tab — your post stays open")
    const requests = captureRequests()
    await send("An image for this post")
    const create = await created(requests)
    expect(openSpy).toHaveBeenCalledTimes(1)
    expect(create.jsonBody).toMatchObject({ capture: { kind: "post", text: "Spring sale starts Monday." } })
    await waitFor(() => expect(tab.location.href).toBe("/studio/sess-made"))
    expect(onStarted).toHaveBeenCalledWith("sess-made")
    expect(mockRouter.push).not.toHaveBeenCalledWith("/studio/sess-made")
    // The turn is no longer this tab's: it waits for the new one.
    expect(sessionStorage.getItem("pending_message_sess-made")).toBeNull()
    expect(JSON.parse(localStorage.getItem("pending_handoff_sess-made") ?? "{}").values).toMatchObject({
      "pending_message_sess-made": "An image for this post",
    })
  })

  it("leaves the post's text out once the user took it off", async () => {
    vi.spyOn(window, "open").mockReturnValue({ location: { href: "" }, close: vi.fn() } as unknown as Window)
    open({ kind: "image", from: "post", action: "create", post: { text: "Spring sale starts Monday.", media: [] } })
    fireEvent.click(await screen.findByTestId("create-in-chat-post-text-remove"))
    expect(screen.getByTestId("create-in-chat-post-text-add")).toBeInTheDocument()
    const requests = captureRequests()
    await send("A lime on a desk")
    const create = await created(requests)
    expect(create.jsonBody).not.toHaveProperty("capture.kind", "post")
  })

  it("Create image holds no video model remembered from Home, and leaves Home's pick as it was", async () => {
    const lite = {
      id: "bytedance/seedance-2.6", label: "Seedance 2.6", summary: "", badges: [], people_ok: true, confirm_first: true,
      prompt_max: 2000, takes_reference_video: false, max_reference_videos: 0, max_reference_seconds: 0, takes_reference_photos: false,
      max_reference_photos: 0, takes_reference_audio: false, max_reference_audios: 0, max_reference_audio_seconds: 0,
      frames: ["first_frame"], aspects: ["9:16"], durations: [4], ui_durations: [4], resolutions: ["480p"],
      sizes: {}, sound: "always", defaults: { aspect: "9:16", duration: 4, resolution: "480p", sound: true },
      prices: { "480p": { "9:16": { "4": { on: 34 } } } }, photo_extra: null,
    }
    server.use(http.get(api("/api/videos/models"), () => HttpResponse.json({
      default_aspect: "9:16", default_model: lite.id, models: [lite], upscalers: [], changers: [], prompt_max: 2000, ui_durations: [4],
    })))
    const remembered = JSON.stringify({ model: lite.id, aspect: "9:16", duration: 4, resolution: "480p", sound: true })
    localStorage.setItem("postory.ai_video.composer", remembered)
    open({ kind: "image", from: "media", action: "create" })
    const input = await screen.findByTestId("chat-composer")
    expect(input).toHaveAttribute("placeholder", "Describe the image: what's in it, the style, the mood…")
    // Only the image's pill: no video one competing with the window's settings.
    await waitFor(() => expect(screen.getByTestId("chat-image-mode")).toBeInTheDocument())
    expect(screen.queryByTestId("chat-video-mode")).toBeNull()
    const requests = captureRequests()
    await send("A lime on a desk")
    const create = await created(requests)
    expect(create.jsonBody).toMatchObject({ message: "A lime on a desk" })
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-made"))
    expect(sessionStorage.getItem("pending_video_defaults_sess-made") ?? "{}").not.toContain("seedance")
    expect(localStorage.getItem("postory.ai_video.composer")).toBe(remembered)
  })


  it("a video's Change opens on the model that changes it, never on the video model remembered from before (MEDIA-07)", async () => {
    const lite = {
      id: "x-ai/grok-imagine-video-1.5-lite", key: "grok-imagine-lite", label: "Grok Imagine Lite", summary: "", badges: [], people_ok: true,
      confirm_first: false, prompt_max: 2000, takes_reference_video: false, takes_reference_photos: false, takes_reference_audio: false,
      frames: ["first_frame"], aspects: ["9:16"], durations: [4], ui_durations: [4], resolutions: ["480p"], sizes: {}, sound: "always",
      defaults: { aspect: "9:16", duration: 4, resolution: "480p", sound: true }, prices: { "480p": { "9:16": { "4": { on: 15 } } } }, photo_extra: null,
    }
    const flux = { id: "black-forest-labs/flux-video-edit", key: "flux", label: "FLUX Video Edit", summary: "", maker: "flux", max_photos: 0, max_seconds: 15, min_seconds: 1, credits_per_second: 5 }
    server.use(http.get(api("/api/videos/models"), () => HttpResponse.json({
      default_aspect: "9:16", default_model: lite.id, models: [lite], upscalers: [], changers: [flux], prompt_max: 2000, ui_durations: [4],
    })))
    localStorage.setItem("postory.ai_video.composer", JSON.stringify({ model: lite.id, aspect: "9:16", duration: 4, resolution: "480p", sound: true }))
    open({ kind: "video", from: "media", action: "change_video", text: "Change this video: ", videoChange: { seconds: 4 } })
    const changers = await screen.findByTestId("ai-video-changers")
    await waitFor(() => expect(within(changers).getByRole("radio", { name: /FLUX Video Edit/ })).toBeChecked())
    // A pick made here still takes its place.
    fireEvent.click(within(screen.getByTestId("ai-video-models")).getByRole("radio", { name: /Grok Imagine Lite/ }))
    await waitFor(() => expect(within(changers).getByRole("radio", { name: /FLUX Video Edit/ })).not.toBeChecked())
    expect(within(screen.getByTestId("ai-video-models")).getByRole("radio", { name: /Grok Imagine Lite/ })).toBeChecked()
    expect(localStorage.getItem("postory.ai_video.composer")).toContain(lite.id)
  })

  it("Create video opens saying it is a video", async () => {
    open({ kind: "video", from: "media", action: "create" })
    expect(await screen.findByTestId("chat-composer")).toHaveValue("Make a video: ")
    // Only the video's pill.
    await waitFor(() => expect(screen.getByTestId("chat-video-mode")).toBeInTheDocument())
    expect(screen.queryByTestId("chat-image-mode")).toBeNull()
  })

  it.each(["media", "post"] as const)("Create image opens saying it is an image, from %s", async (from) => {
    open({ kind: "image", from, action: "create", ...(from === "post" ? { post: { text: "Spring sale starts Monday.", media: [] } } : {}) })
    expect(await screen.findByTestId("chat-composer")).toHaveValue("Make an image: ")
  })

  it.each(["image", "video"] as const)("Create %s sends nothing until something is asked past its opening words (chat d0b1e317)", async (kind) => {
    open({ kind, from: "media", action: "create" })
    const input = await screen.findByTestId("chat-composer")
    await waitFor(() => expect(input).not.toHaveValue(""))
    const opening = (input as HTMLTextAreaElement).value
    await waitFor(() => expect(screen.getByTestId("chat-send")).toBeDisabled())
    const requests = captureRequests()
    fireEvent.keyDown(input, { key: "Enter" })
    fireEvent.change(input, { target: { value: `${opening}a lime` } })
    await waitFor(() => expect(screen.getByTestId("chat-send")).toBeEnabled())
    expect((await requests.matching(/\/api\/sessions$/)).filter((r) => r.method === "POST")).toHaveLength(0)
    fireEvent.click(screen.getByTestId("chat-send"))
    expect((await created(requests)).jsonBody).toMatchObject({ message: `${opening}a lime` })
  })

  it("the post's text is enough to ask an image for, its opening words alone are not", async () => {
    open({ kind: "image", from: "post", action: "create", post: { text: "Spring sale starts Monday.", media: [] } })
    await waitFor(() => expect(screen.getByTestId("chat-send")).toBeEnabled())
    fireEvent.click(await screen.findByTestId("create-in-chat-post-text-remove"))
    await waitFor(() => expect(screen.getByTestId("chat-send")).toBeDisabled())
  })

  it.each(["image", "video"] as const)("Create %s says its message is for that, whatever the box says", async (kind) => {
    open({ kind, from: "media", action: "create" })
    const requests = captureRequests()
    await send("A lime on a desk")
    await created(requests)
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-made"))
    const asked = (of: string) => JSON.parse(sessionStorage.getItem(`pending_${of}_defaults_sess-made`) ?? "{}").asked
    expect([asked("image"), asked("video")]).toEqual(kind === "image" ? [true, undefined] : [undefined, true])
  })

  it("a failed start closes the blank tab and says why in the window", async () => {
    const tab = { location: { href: "about:blank" }, close: vi.fn() }
    vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window)
    server.use(http.post(api("/api/sessions"), () => HttpResponse.json({ detail: "boom" }, { status: 500 })))
    const { onStarted } = open({ kind: "image", from: "post", action: "create", post: { text: "", media: [] } })
    await send("A lime on a desk")
    await waitFor(() => expect(tab.close).toHaveBeenCalled())
    expect(await screen.findByTestId("create-in-chat-error")).toBeInTheDocument()
    expect(onStarted).not.toHaveBeenCalled()
    // The composer comes back with the words, the starting line gone.
    expect(screen.queryByTestId("create-in-chat-starting")).toBeNull()
    expect(screen.getByTestId("chat-composer")).toHaveValue("A lime on a desk")
  })
})
