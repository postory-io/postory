/**
 * A card's image turn held by the composer (Regenerate…, Try again…) with elements in its
 * prompt: the price with photos, the model's limit counting their pictures, the
 * refusal before and after the send.
 */
import { useEffect, useState } from "react";
import { act } from "@testing-library/react";
import { http, HttpResponse, type HttpHandler } from "msw";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ELEMENT_WAIT_MS } from "@/components/elements/useElementImages";
import { resetAiImageModelsCache } from "@/components/media/useAiImageModels";
import { useChatInputState } from "@/hooks/useChatInputState";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { ApiError } from "@/services/api";
import { networksCatalog } from "@/test/factories/networks";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { screen, userEvent, waitFor } from "@/test/render";
import { renderWith } from "@/test/render/providers";
import type { ImageTurnRequest } from "@/types/session";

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

const image = (n: number, available = true) => ({
  asset_id: `a${n}`, url: available ? `https://cdn.test/a${n}.png` : null, width: 8, height: 8, alt_text: null, available,
});
const item = (slug: string, images: ReturnType<typeof image>[]) => ({
  id: `b-${slug}`, slug, name: slug, text: "words", images, order: 0, last_used_at: null,
  created_at: "2026-11-30T08:00:00Z", updated_at: "2026-11-30T08:00:00Z",
});
const ITEMS = [
  item("logo", [image(1), image(2)]), item("team", [image(2), image(3)]), item("gone", [image(4, false)]), item("mood", [image(5)]),
];

type Submit = (options: ChatInputOptions) => Promise<void>;
let fill: (next: ComposerFill) => void = () => {};

function Composer({ onSubmit, sendBlockedReason }: { onSubmit: Submit; sendBlockedReason?: string }) {
  const state = useChatInputState({ scope: "posts" });
  const [value, onValueChange] = useState("");
  const imageSettings = useComposerImageSettings({ source: "composer_chat" });
  useEffect(() => { fill = imageSettings.fill; });
  return <ChatInput {...state} simple modeSlug="auto" value={value} onValueChange={onValueChange} imageSettings={imageSettings} sendBlockedReason={sendBlockedReason} onSubmit={onSubmit} />;
}

const turn = (prompt: string): ImageTurnRequest => ({
  prompt, model: "m", aspect: "1:1", references: [], target: { kind: "chat" }, idempotencyKey: "k", source: "result_regenerate",
});

const KIT = http.get(api("/api/elements"), () => HttpResponse.json({ items: ITEMS, limit: 100 }));

async function held(prompt: string, onSubmit: Submit = async () => {}, kit: HttpHandler = KIT) {
  server.use(kit);
  renderWith(<Composer onSubmit={onSubmit} />, { auth: { user: makeUser() }, referenceData: true });
  const field = await screen.findByTestId("chat-composer");
  act(() => fill({ source: "result_regenerate", turn: turn(prompt), text: "Regenerate photo 1" }));
  await waitFor(() => expect(screen.getByTestId("held-image-chip")).toHaveTextContent(/credits|photos|Checking/));
  return field as HTMLTextAreaElement;
}

afterEach(() => { vi.useRealTimers(); });
beforeEach(() => {
  localStorage.clear();
  resetAiImageModelsCache();
  setNetworksCatalog(networksCatalog());
  vi.mocked(toast).mockClear();
});

describe("a held image turn whose prompt names elements", () => {





  it("past the model's limit it says so and is not sent; a file two items share counts once", async () => {
    const onSubmit = vi.fn<Submit>(async () => {});
    const field = await held("@logo @team @mood", onSubmit);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The model takes up to 3 photos, counting element images. This image has 4.",
    );
    await userEvent.type(field, "{Enter}");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(field).toHaveValue("Regenerate photo 1");
    // Other words are a message the agent reads: it goes.
    await userEvent.type(field, " again{Enter}");
    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
  });


});


it("a held structured image bypasses the text credit hold, while edited words stay held", async () => {
  const onSubmit = vi.fn<Submit>(async () => {});
  const { getAiImageModels } = await import("@/services/aiImages");
  vi.mocked(getAiImageModels).mockResolvedValueOnce({
    models: [{ id: "m", label: "Free", price_credits: 0, price_credits_with_photos: 0, max_references: 3,
      match_aspects: [], default_resolution: "1K", resolutions: [{ id: "1K", side: 1024, price_credits: 0, price_credits_with_photos: 0 }] }],
    default_model: "m", aspects: ["1:1"], match_aspects: [], prompt_max: 2000,
  });
  server.use(KIT);
  renderWith(<Composer onSubmit={onSubmit} sendBlockedReason="No text credits" />, { auth: { user: makeUser() }, referenceData: true });
  const field = await screen.findByTestId("chat-composer");
  act(() => fill({ turn: turn("a picture"), text: "Regenerate photo 1" }));
  await waitFor(() => expect(screen.getByTestId("chat-send")).toBeEnabled());
  const user = userEvent.setup();
  await user.clear(field);
  await user.type(field, "edited words");
  expect(screen.getByTestId("chat-send")).toBeDisabled();
  act(() => fill({ turn: turn("a picture"), text: "Regenerate photo 1" }));
  await waitFor(() => expect(screen.getByTestId("chat-send")).toBeEnabled());
  await user.click(screen.getByTestId("chat-send"));
  expect(onSubmit).toHaveBeenCalledOnce();
  expect(onSubmit.mock.calls[0][0].imageTurn).toMatchObject({ model: "m", prompt: "a picture" });
});


it.each(["m", "unknown"])("a paid or unknown held image keeps the text credit hold (%s)", async (model) => {
  server.use(KIT);
  renderWith(<Composer onSubmit={async () => {}} sendBlockedReason="No text credits" />, { auth: { user: makeUser() }, referenceData: true });
  await screen.findByTestId("chat-composer");
  act(() => fill({ turn: { ...turn("a picture"), model }, text: "Regenerate photo 1" }));
  await screen.findByTestId("held-image-chip");
  expect(screen.getByTestId("chat-send")).toBeDisabled();
});
