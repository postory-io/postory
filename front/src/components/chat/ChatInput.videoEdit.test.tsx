/**
 * A post video's Edit: the composer keeps the post and the video the new clip takes
 * the place of, and the send carries them in `videoDefaults` — its words edited too; another card's fill or an
 * emptied box drops them.
 */
import { useEffect, useState } from "react";
import { act } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { resetAiImageModelsCache } from "@/components/media/useAiImageModels";
import { useChatInputState } from "@/hooks/useChatInputState";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";
import { makeUser } from "@/test/factories/user";
import { screen, userEvent, waitFor } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { ChatInput, type ChatInputOptions } from "./ChatInput";
import { useComposerImageSettings, type ComposerFill } from "./imageMode/useComposerImageSettings";

vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => ({ state: "active", isReadOnly: false, plan: "pro", planFirst: () => false }) }));
vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }));
vi.mock("@/services/aiImages", () => ({
  MATCH_ASPECT: "match",
  getAiImageModels: vi.fn(async () => ({
    models: [{ id: "m", label: "Nano", price_credits: 14, price_credits_with_photos: 16, max_references: 3, match_aspects: [] }],
    default_model: "m", aspects: ["1:1", "4:5", "16:9"], match_aspects: [], prompt_max: 2000,
  })),
}));

type Submit = (options: ChatInputOptions) => Promise<void>;
let fill: (next: ComposerFill) => void = () => {};

function Composer({ onSubmit }: { onSubmit: Submit }) {
  const state = useChatInputState({ scope: "posts" });
  const [value, onValueChange] = useState("");
  const imageSettings = useComposerImageSettings({ source: "composer_chat" });
  useEffect(() => { fill = imageSettings.fill; });
  return <ChatInput {...state} simple modeSlug="auto" value={value} onValueChange={onValueChange} imageSettings={imageSettings} onSubmit={onSubmit} />;
}

const VIDEO = { model: "grok", choice: { aspect: "9:16", duration: 6, resolution: "480p", sound: true }, references: [] };
const EDIT: ComposerFill = { text: "Make a video: she waves", video: VIDEO, videoReplace: { sessionPostId: "sp2", mediaId: "m2" } };

beforeEach(() => {
  localStorage.clear();
  resetAiImageModelsCache();
  setNetworksCatalog(networksCatalog());
});

async function edited(onSubmit: Submit) {
  renderWith(<Composer onSubmit={onSubmit} />, { auth: { user: makeUser() }, referenceData: true });
  const field = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
  act(() => fill(EDIT));
  await waitFor(() => expect(field.value).toBe("Make a video: she waves"));
  return field;
}

describe("a post video's Edit in the composer", () => {
  it("sends the post and its video with the words, edited too; the next message carries none", async () => {
    const onSubmit = vi.fn<Submit>(async () => {});
    const field = await edited(onSubmit);
    await userEvent.type(field, " at night{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit.mock.calls[0][0].message).toBe("Make a video: she waves at night");
    expect(onSubmit.mock.calls[0][0].videoDefaults).toMatchObject({ replacePostId: "sp2", replaceMediaId: "m2" });

    await userEvent.type(field, "and a post about it{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2));
    expect(onSubmit.mock.calls[1][0].videoDefaults).toBeUndefined();
  });

  it.each(["black-forest-labs/flux-video-edit", "fal-ai/bytedance-upscaler/standard"])("sends a sample's tool %s once without changing the saved pick", async (model) => {
    const onSubmit = vi.fn<Submit>(async () => {});
    const field = await edited(onSubmit);
    const before = localStorage.getItem("postory.ai_video.composer");
    act(() => fill({ text: "Edit Video 1", example: { video: null, videoTool: model, image: null } }));
    await waitFor(() => expect(field.value).toBe("Edit Video 1"));
    await userEvent.type(field, "{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit.mock.calls[0][0].videoDefaults).toEqual({ model });
    act(() => fill({ text: "Write a post", example: { video: null, image: null } }));
    await waitFor(() => expect(field.value).toBe("Write a post"));
    await userEvent.type(field, "{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2));
    expect(onSubmit.mock.calls[1][0].videoDefaults).toEqual({});
    expect(localStorage.getItem("postory.ai_video.composer")).toBe(before);
  });

  // The send takes the replaced video with the words; refused, both come back, unless the box moved on.
  it("a refused send keeps the video to replace for the resend", async () => {
    const onSubmit = vi.fn<Submit>(async () => {}).mockRejectedValueOnce(new Error("offline"));
    const field = await edited(onSubmit);
    await userEvent.type(field, "{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(field.value).toBe("Make a video: she waves"));
    await userEvent.type(field, "{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2));
    for (const [options] of onSubmit.mock.calls) expect(options.videoDefaults).toMatchObject({ replacePostId: "sp2", replaceMediaId: "m2" });
  });

  it("a refused send whose box is then emptied leaves no video for the next message", async () => {
    const onSubmit = vi.fn<Submit>(async () => {}).mockRejectedValueOnce(new Error("offline"));
    const field = await edited(onSubmit);
    await userEvent.type(field, "{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(field.value).toBe("Make a video: she waves"));
    await userEvent.clear(field);
    await userEvent.type(field, "a new idea{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2));
    expect(onSubmit.mock.calls[1][0].videoDefaults).toBeUndefined();
  });

  it("another card's fill while the send is out keeps its own turn when the send is refused, both texts in the box", async () => {
    let refuse: (err: Error) => void = () => {};
    const onSubmit = vi.fn<Submit>(async () => {}).mockReturnValueOnce(new Promise((_, reject) => { refuse = reject; }));
    const field = await edited(onSubmit);
    await userEvent.type(field, "{Enter}");
    await waitFor(() => expect(field.value).toBe(""));
    act(() => fill({ text: "Create an image for post 2" }));
    await waitFor(() => expect(field.value).toBe("Create an image for post 2"));
    await act(async () => refuse(new Error("offline")));
    await waitFor(() => expect(field.value).toBe("Make a video: she waves\nCreate an image for post 2"));
    await userEvent.type(field, "{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2));
    expect(onSubmit.mock.calls[1][0].videoDefaults).toBeUndefined();
  });

  it("another card's fill drops it", async () => {
    const onSubmit = vi.fn<Submit>(async () => {});
    const field = await edited(onSubmit);
    act(() => fill({ text: "Create an image for post 2" }));
    await waitFor(() => expect(field.value).toBe("Create an image for post 2"));
    await userEvent.type(field, "{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit.mock.calls[0][0].videoDefaults).toBeUndefined();
  });
});
