/** The account's AI models and this browser's memory of them, kept level. */
import { beforeEach, describe, expect, it, vi } from "vitest"

import { readLastPick, rememberPick } from "@/components/media/aiImageMemory"
import { readComposerVideo, readVideoPick, rememberComposerVideo } from "@/lib/aiVideoMemory"
import { getCreatorSettings, updateCreatorSettings } from "@/services/creator-settings"

const NONE = { text: null, image: null, video: null }
const SEEDREAM = "bytedance-seed/seedream-5-5"

vi.mock("@/services/creator-settings", () => ({
  getCreatorSettings: vi.fn(),
  updateCreatorSettings: vi.fn(async () => ({})),
}))

async function fresh() {
  vi.resetModules()
  return import("./savedModels")
}

beforeEach(() => {
  localStorage.clear()
  vi.mocked(updateCreatorSettings).mockClear()
  vi.mocked(getCreatorSettings).mockReset()
})

describe("the account's models", () => {
  it("a model named in an AI app becomes the one picked here, and the open pickers hear of it", async () => {
    const saved = await fresh()
    const heard = vi.fn()
    saved.syncSavedModels("u1", NONE)
    saved.onSavedModels(heard)
    rememberPick("m/old", "1:1", "2K")
    saved.syncSavedModels("u1", { text: "grok", image: "m/new", video: "v/new" })
    expect(heard).toHaveBeenCalledTimes(1)
    expect(readLastPick()).toEqual({ model: "m/new", aspect: "1:1", resolution: "2K" })
    expect([readComposerVideo().model, readVideoPick().model, saved.savedTextModel()]).toEqual(["v/new", "v/new", "grok"])
    // The same answer again changes nothing: a pick made for one message stays.
    rememberPick("m/just-now", null)
    saved.syncSavedModels("u1", { text: "grok", image: "m/new", video: "v/new" })
    expect(heard).toHaveBeenCalledTimes(1)
    expect(readLastPick().model).toBe("m/just-now")
  })

  it("a pick here goes to the account once", async () => {
    const saved = await fresh()
    saved.syncSavedModels("u1", NONE)
    await saved.saveModel("image", "m/mine")
    await saved.saveModel("image", "m/mine")
    expect(vi.mocked(updateCreatorSettings).mock.calls).toEqual([[{ ai_models: { image: "m/mine" } }]])
  })

  it("an answer that comes while a pick is being saved is read again after it", async () => {
    const saved = await fresh()
    saved.syncSavedModels("u1", NONE)
    vi.mocked(getCreatorSettings).mockResolvedValue({ agent_preferences: { ai_models: { text: "grok", image: "m/new", video: null } } } as never)
    let finish = () => {}
    vi.mocked(updateCreatorSettings).mockImplementationOnce(() => new Promise((resolve) => { finish = () => resolve({} as never) }))
    const saving = saved.saveModel("text", "grok")
    await saved.refreshSavedModels()
    expect(readLastPick().model).toBeNull()
    finish()
    await saving
    await vi.waitFor(() => expect(readLastPick().model).toBe("m/new"))
  })

  it("what this browser remembered before is taken to the account, the old Seedream default is not", async () => {
    rememberPick(SEEDREAM, "4:5", "2K")
    rememberComposerVideo({ model: "v/mine", aspect: null, duration: null, resolution: null, sound: null })
    const saved = await fresh()
    saved.syncSavedModels("u1", NONE)
    await vi.waitFor(() => expect(updateCreatorSettings).toHaveBeenCalledWith({ ai_models: { video: "v/mine" } }))
    expect(updateCreatorSettings).toHaveBeenCalledTimes(1)
    expect(readLastPick()).toEqual({ model: null, aspect: "4:5", resolution: "2K" })
    expect(readComposerVideo().model).toBe("v/mine")
  })

  it("another account signed in here starts with its own models", async () => {
    const saved = await fresh()
    saved.syncSavedModels("u1", { ...NONE, image: "m/first" })
    saved.syncSavedModels("u2", NONE)
    expect(readLastPick().model).toBeNull()
    expect(updateCreatorSettings).not.toHaveBeenCalled()
  })

  it("the account is read again after a turn, and a failed read changes nothing", async () => {
    const saved = await fresh()
    saved.syncSavedModels("u1", NONE)
    vi.mocked(getCreatorSettings).mockRejectedValueOnce(new Error("offline"))
    await saved.refreshSavedModels()
    expect(saved.savedTextModel()).toBeNull()
    vi.mocked(getCreatorSettings).mockResolvedValueOnce({ agent_preferences: { ai_models: { ...NONE, text: "opus" } } } as never)
    await saved.refreshSavedModels()
    expect(saved.savedTextModel()).toBe("opus")
  })
})
