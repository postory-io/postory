/** The composer's image settings (contract S5b — no image mode): the icon after the format row
 * (Skills and the elements stay by Send) opens the image settings only — the model with its prices, the shape; it never
 * draws and changes nothing about the message. Every message carries the settings as its image defaults; a
 * dot on the icon says they are not the defaults, and a pick is remembered. A result's Edit puts its image in
 * the strip with "What should change?" and the focus; a post card's Generate image puts its words there. */
import { useEffect, useState } from "react";
import { act, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import analytics from "@/lib/analytics";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import { makeReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";
import { resetAiImageModelsCache } from "@/components/media/useAiImageModels";
import type { ChatPhoto } from "@/types/session";
import { ChatInput, type ChatInputProps } from "./ChatInput";
import { useChatAttachments } from "./attachments/useChatAttachments";
import { useComposerImageSettings, type ComposerFill } from "./imageMode/useComposerImageSettings";

const access = vi.hoisted(() => {
  const state = { isReadOnly: false, planFirst: vi.fn(() => state.isReadOnly) };
  return state;
});
vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => access }));
vi.mock("@/services/aiImages", () => ({
  MATCH_ASPECT: "match",
  getAiImageModels: vi.fn(async () => ({
    models: [
      { id: "google/gemini-nano-banana-3", label: "Nano Banana 3", hint: "Fast, everyday images", price_credits: 14, price_credits_with_photos: 16, max_references: 3, match_aspects: [],
        default_resolution: "1K", resolutions: [
          { id: "1K", side: 1024, price_credits: 14, price_credits_with_photos: 16 },
          { id: "2K", side: 2048, price_credits: 18, price_credits_with_photos: 20 },
          { id: "4K", side: 4096, price_credits: 40, price_credits_with_photos: 42 },
        ] },
      { id: "xai/grok-imagine", label: "Grok Imagine", hint: "Bold looks", price_credits: 10, price_credits_with_photos: 10, max_references: 1, match_aspects: [],
        default_resolution: "1K", resolutions: [
          { id: "1K", side: 1024, price_credits: 10, price_credits_with_photos: 10 },
          { id: "2K", side: 2048, price_credits: 14, price_credits_with_photos: 14 },
        ] },
    ],
    default_model: "google/gemini-nano-banana-3", aspects: ["1:1", "4:5", "16:9"], match_aspects: [], prompt_max: 2000,
  })),
}));

const PHOTO: ChatPhoto = { id: "cp7", n: 3, url: "https://cdn.test/cp7.png" };
const outside: { fill: ((fill: ComposerFill) => void) | null } = { fill: null };

function Composer({ withPhotos = true, ...props }: Partial<ChatInputProps> & { withPhotos?: boolean }) {
  const state = useChatInputState({ scope: "posts" });
  const [value, onValueChange] = useState("");
  const attachments = useChatAttachments({ enabled: true });
  const imageSettings = useComposerImageSettings({ source: "composer_chat" });
  useEffect(() => {
    outside.fill = imageSettings.fill;
  });
  return (
    <ChatInput
      {...state} value={value} onValueChange={onValueChange}
      attachments={withPhotos ? attachments : undefined} imageSettings={imageSettings} {...props}
    />
  );
}

function mount(props: Partial<ChatInputProps> & { withPhotos?: boolean }) {
  return renderWithProviders(
    <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
      <Composer {...props} />
    </ReferenceDataContext.Provider>,
  );
}

const icon = () => screen.findByTestId("chat-image-mode");
const textbox = () => screen.getByTestId("chat-composer");

beforeEach(() => {
  access.isReadOnly = false;
  access.planFirst.mockClear();
  localStorage.clear();
  resetAiImageModelsCache();
  outside.fill = null;
  vi.mocked(analytics.capture).mockClear();
});

describe.each([false, true])("the composer's image settings (simple=%s)", (simple) => {
  it("the pill follows the attach tile and the format row, before Skills and the elements (which stay by Send)", async () => {
    mount({ simple, onSubmit: vi.fn() });
    const button = await icon();
    expect(button).toHaveAccessibleName("Image settings: Nano Banana 3");
    expect(button).toHaveTextContent(/^Nano Banana 3$/);
    expect(button).not.toHaveAttribute("aria-pressed");
    const order = Array.from(document.querySelectorAll("[aria-label='Attach photos'], [data-testid=chat-image-mode], [data-testid=context-selector]"))
      .map((el) => el.getAttribute("data-testid") ?? el.getAttribute("aria-label"));
    expect(order.indexOf("Attach photos")).toBeLessThan(order.indexOf("chat-image-mode"));
    if (order.includes("context-selector")) expect(order.indexOf("chat-image-mode")).toBeLessThan(order.indexOf("context-selector"));
  });


  it("every message carries the settings; a changed pick is in the pill’s words and is remembered", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => {});
    mount({ simple, onSubmit });
    await user.type(textbox(), "a post about lighthouses");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0]![0]).toMatchObject({
      message: "a post about lighthouses",
      imageDefaults: { model: "google/gemini-nano-banana-3", aspect: "4:5", resolution: "1K" },
    });
    expect(onSubmit.mock.calls[0]![0]).not.toHaveProperty("image");
    expect(onSubmit.mock.calls[0]![0].intent).toBeUndefined();

    const look = (await icon()).className;
    await user.click(await icon());
    const panel = await screen.findByTestId("chat-image-popover");
    await user.click(within(panel).getByRole("radio", { name: "Grok Imagine" }));
    await user.click(within(panel).getByRole("radio", { name: "Wide 16:9" }));
    await user.keyboard("{Escape}");
    await waitFor(async () => expect(await icon()).toHaveAttribute("data-changed"));
    // Its words alone say it, like the model pill: no colour.
    expect(await icon()).toHaveTextContent(/^Grok Imagine · 16:9$/);
    expect((await icon()).className).toBe(look);
    expect(JSON.parse(localStorage.getItem("postory.ai_image.last_pick") ?? "{}")).toEqual({ model: "xai/grok-imagine", aspect: "16:9", resolution: null });

    await user.type(textbox(), "and create an image for it");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2));
    expect(onSubmit.mock.calls[1]![0].imageDefaults).toEqual({ model: "xai/grok-imagine", aspect: "16:9", aspectPicked: true, resolution: "1K" });
  });

  it("a remembered pick is the settings of the next composer", async () => {
    localStorage.setItem("postory.ai_image.last_pick", JSON.stringify({ model: "xai/grok-imagine", aspect: "4:5" }));
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => {});
    mount({ simple, onSubmit });
    await waitFor(async () => expect(await icon()).toHaveAttribute("data-changed"));
    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0]![0].imageDefaults).toEqual({ model: "xai/grok-imagine", aspect: "4:5", aspectPicked: true, resolution: "1K" });
  });


  it("a remembered tier is the next composer's", async () => {
    localStorage.setItem("postory.ai_image.last_pick", JSON.stringify({ model: null, aspect: null, resolution: "2K" }));
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => {});
    mount({ simple, onSubmit });
    await waitFor(async () => expect(await icon()).toHaveAttribute("data-changed"));
    await user.type(textbox(), "hello");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0]![0].imageDefaults).toEqual({ model: "google/gemini-nano-banana-3", aspect: "4:5", aspectPicked: false, resolution: "2K" });
  });

  it("a result's Edit: its image in the strip, \"What should change?\", the focus; the message carries it as a photo", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => {});
    mount({ simple, onSubmit });
    await icon();
    act(() => outside.fill!({ source: "result_edit", editing: true, photos: [{ kind: "chat_photo", photo: PHOTO }] }));
    await waitFor(() => expect(textbox()).toHaveFocus());
    expect(textbox()).toHaveAttribute("placeholder", "What should change?");
    expect(screen.getAllByTestId("chat-attachment").map((tile) => tile.querySelector("img")?.getAttribute("src"))).toEqual([PHOTO.url]);
    await user.type(textbox(), "make it darker");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    // A photo in the message: "Like the photo" unless a shape was picked; the edit's photo is the one it changes.
    expect(onSubmit.mock.calls[0]![0]).toMatchObject({
      message: "make it darker",
      imageDefaults: { model: "google/gemini-nano-banana-3", aspect: "match", editPhotoId: PHOTO.id },
    });
    expect(onSubmit.mock.calls[0]![0].photos?.length).toBe(1);
    await waitFor(() => expect(textbox()).not.toHaveAttribute("placeholder", "What should change?"));
  });

  it("an Edit's photo taken off the strip is no edit any more: the next message names none", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => {});
    mount({ simple, onSubmit });
    await icon();
    act(() => outside.fill!({ source: "result_edit", editing: true, photos: [{ kind: "chat_photo", photo: PHOTO }] }));
    await waitFor(() => expect(textbox()).toHaveAttribute("placeholder", "What should change?"));
    await user.click(screen.getByRole("button", { name: "Remove photo" }));
    expect(textbox()).not.toHaveAttribute("placeholder", "What should change?");
    await user.type(textbox(), "a post about tea");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit.mock.calls[0]![0].imageDefaults).not.toHaveProperty("editPhotoId");
  });

  it("a sent edit is over: the next message, the same photo attached again by hand, names no edit", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<NonNullable<ChatInputProps["onSubmit"]>>(async () => {});
    mount({ simple, onSubmit });
    await icon();
    act(() => outside.fill!({ source: "result_edit", editing: true, photos: [{ kind: "chat_photo", photo: PHOTO }] }));
    await waitFor(() => expect(textbox()).toHaveFocus());
    await user.type(textbox(), "warmer");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    act(() => outside.fill!({ source: "result_edit", photos: [{ kind: "chat_photo", photo: PHOTO }] }));
    await waitFor(() => expect(screen.getAllByTestId("chat-attachment")).toHaveLength(1));
    await user.type(textbox(), "a caption for it");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2));
    expect(onSubmit.mock.calls[1]![0].imageDefaults).not.toHaveProperty("editPhotoId");
  });

  it("a post card's Generate image: its words in the composer, the caret at the end, the focus", async () => {
    mount({ simple, onSubmit: vi.fn() });
    await icon();
    act(() => outside.fill!({ source: "post_card", text: "Create an image for post 2" }));
    await waitFor(() => expect(textbox()).toHaveFocus());
    expect(textbox()).toHaveValue("Create an image for post 2");
    expect((textbox() as HTMLTextAreaElement).selectionStart).toBe("Create an image for post 2".length);
  });

  it("can be set while a turn runs, and in view mode", async () => {
    const { rerender } = mount({ simple, isLoading: true });
    expect(await icon()).toBeEnabled();
    access.isReadOnly = true;
    rerender(
      <ReferenceDataContext.Provider value={makeReferenceValue({ data: makeReferenceData() })}>
        <Composer simple={simple} />
      </ReferenceDataContext.Provider>,
    );
    expect(screen.getByTestId("chat-image-mode")).toBeEnabled();
  });

  it("is not there where the attach tile is not (the Formatter)", async () => {
    mount({ simple, withPhotos: false });
    await screen.findByRole("button", { name: "Send message" });
    expect(screen.queryByTestId("chat-image-mode")).toBeNull();
  });
});
