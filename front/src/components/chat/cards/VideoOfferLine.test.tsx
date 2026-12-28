/** A reply's video offer: it shows what one click makes — the words, the start
 * photo, where, the model, length, shape, quality and price — and starts only on Generate
 * (the card's inputs, its offer, a new key per press); then it follows the click (Making your
 * video… with its step), says Made, or why it failed (by code) — a real-person refusal offers
 * Grok Imagine Lite in one click; short of credits it waits on Buy credits; read-only or an older
 * reply's offer starts nothing. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { transformActionCards } from "@/services/actionCards";
import { ApiError } from "@/services/apiError";
import type { ActionCard } from "@/types/session";

const prices = (credits: Record<string, number>) => ({ "480p": { "9:16": Object.fromEntries(Object.entries(credits).map(([s, c]) => [s, { on: c, off: c }])) }, "720p": { "9:16": Object.fromEntries(Object.entries(credits).map(([s, c]) => [s, { on: c * 2, off: c * 2 }])) } });
const model = (id: string, label: string, credits: Record<string, number>, over: Record<string, unknown> = {}) => ({
  id, label, summary: "", badges: [], aspects: ["9:16"], durations: Object.keys(credits).map(Number), ui_durations: [],
  resolutions: ["480p", "720p"], sound: "optional", frames: ["first_frame"], people_ok: true,
  defaults: { aspect: "9:16", duration: Number(Object.keys(credits)[0]), resolution: "720p", sound: true },
  prices: prices(credits), photo_extra: null, ...over,
});
const CATALOGUE = {
  models: [
    model("bytedance/seedance-2.6", "Seedance 2.6", { 4: 50, 5: 60 }, { people_ok: false, takes_reference_photos: true, max_reference_photos: 9, takes_reference_audio: true, max_reference_audios: 3, max_reference_audio_seconds: 15 }),
    model("x-ai/grok-imagine-video-1.5-lite", "Grok Imagine Lite", { 4: 40, 6: 60, 8: 80 }),
    model("alibaba/happywan", "HappyWan", { 4: 40, 5: 50 }, {
      people_ok: false,  // not the way out of the refusals below: theirs is Grok Imagine Lite
      takes_reference_photos: true, max_reference_photos: 9, takes_reference_audio: true, max_reference_audios: 5, max_reference_audio_seconds: 15,
      takes_reference_video: true, max_reference_videos: 5, max_reference_seconds: 45,
      reference_prices: { "480p": { "9:16": { "8": 60 } }, "720p": { "9:16": { "8": 120 } } },
    }),
  ],
  default_model: "bytedance/seedance-2.6",
  people_model: "x-ai/grok-imagine-video-1.5-lite",
  retired: {},
  upscalers: [{ key: "bytedance_standard", id: "fal-ai/bytedance-upscaler/standard", label: "ByteDance Standard", maker: "ByteDance", summary: "", credits_per_second: 1, max_seconds: 180, part_seconds: 30 }],
  changers: [{ key: "flux", id: "black-forest-labs/flux-video-edit", label: "FLUX Video Edit", maker: "black-forest-labs", max_photos: 0 }],
};

const api = vi.hoisted(() => ({ request: vi.fn(), poll: vi.fn(), refit: vi.fn(), upscale: vi.fn() }));
vi.mock("@/services/aiVideos", () => ({
  getAiVideoModels: vi.fn(async () => CATALOGUE),
  lastAiVideoModels: () => CATALOGUE,
  getAiVideoGeneration: (id: string) => api.poll(id),
  refitVideoPrompt: (input: unknown) => api.refit(input),
  startUpscale: (input: unknown) => api.upscale(input),
}));
// The user's elements, and the gallery as one button per element (its tile's plus).
const elementFile = (assetId: string, mediaType: "image" | "audio", durationSeconds: number | null = null) => ({ assetId, url: `https://cdn.test/${assetId}`, width: null, height: null, altText: null, available: true, mediaType, durationSeconds, fileName: `${assetId}.file` });
const ELEMENTS = [
  { id: "e-cafe", slug: "cafe", name: "Cafe", category: "location", text: "", images: [elementFile("cafe-photo", "image")], voice: null },
  { id: "e-ann", slug: "ann", name: "Ann", category: "character", text: "", images: [elementFile("ann-photo", "image")], voice: { id: "e-ann-voice", slug: "ann-voice", name: "Ann voice" } },
  { id: "e-ann-voice", slug: "ann-voice", name: "Ann voice", category: "voice", text: "", images: [elementFile("ann-audio", "audio", 8)], voice: null },
];
vi.mock("@/hooks/useElements", () => ({ useElements: () => ({ items: ELEMENTS, isLoading: false, failed: false, refresh: vi.fn() }) }));
vi.mock("@/components/elements/ElementsGallery", () => ({
  ElementsGallery: ({ onToggle }: { onToggle: (item: unknown) => void }) => <>{ELEMENTS.map((e) => <button key={e.id} type="button" data-testid={`pick-${e.slug}`} onClick={() => onToggle(e)} />)}</>,
}));
vi.mock("@/components/media/MediaLibraryDialog", () => ({ MediaLibraryDialog: () => null }));
vi.mock("@/services/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/api")>()),
  apiRequest: (path: string, init: unknown) => api.request(path, init),
}));
vi.mock("@/services/posts", () => ({ createSessionShadow: vi.fn(async () => ({ db_post_id: "db-post-9" })) }));
vi.mock("@/services/usage", () => ({ notifyCreditsSpent: vi.fn() }));
vi.mock("@/lib/reportClientError", () => ({ reportClientError: vi.fn() }));
const dialogMounts = vi.hoisted(() => ({ n: 0 }));
vi.mock("@/components/media/AiVideoDialog", async () => {
  const { useState } = await import("react");
  return {
    AiVideoDialog: function AiVideoDialog({ open, mode, prefill, onGenerated, onChange }: { open: boolean; mode?: string; onChange?: (next: unknown) => void; onGenerated?: () => void; prefill: { model: string; references?: { kind?: string; id: string; seconds: number | null }[] } }) {
      // Which mount this is: a remount loses the window's state (its made clip).
      const [mount] = useState(() => ++dialogMounts.n);
      if (mode === "settings") return open ? <button type="button" data-testid="settings-pick-seedance" onClick={() => onChange?.({ model: "bytedance/seedance-2.6", choice: { aspect: "9:16", duration: 4, resolution: "720p", sound: true } })} /> : null;
      return open
        ? <div data-testid="video-dialog" data-mount={mount} data-references={JSON.stringify(prefill.references ?? [])}>{prefill.model}<button type="button" data-testid="video-dialog-made" onClick={() => onGenerated?.()} /></div>
        : null;
    },
  };
});
const gate = { creditBalance: 300 as number | "unlimited" | null };
vi.mock("@/contexts/CalendarGateContext", () => ({ useOptionalCalendarGate: () => gate }));
const openBuyCredits = vi.fn();
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits })));

const trialRefuses = vi.hoisted(() => ({ over: Infinity }));
vi.mock("@/components/billing/plans/TrialNote", () => ({
  TrialNote: ({ price }: { price: number }) => <p data-testid="trial-note-video">{price}</p>,
  useTrialRefuses: () => (price: number | null) => price !== null && price > trialRefuses.over,
}));

import { resetAiVideoModelsCache } from "@/components/media/useAiVideoGeneration";
import { hintOf } from "@/test/support/hint";

import type { VideoCardActions } from "./videoCardParts";
import { VideoOfferLine } from "./VideoOfferLine";

const OFFER = "7f0c2a9e-1b3d-4e5f-8a6b-9c0d1e2f3a4b";

/** From here the wait before a changed prompt is fitted (`REFIT_WAIT_MS`) is over when the test says so. */
function refitClock() {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
  return () => act(() => { vi.advanceTimersByTime(1000); });
}

const tiles = () => screen.getAllByTestId("video-confirm-reference").map((tile) => tile.dataset.key);
/** A checked offer in a place of the user's. */
const shop = {
  confirm: true, sent_prompt: "A walk in the shop (reference photo 1)", start_frame: null,
  reference_photos: [{ kind: "library", id: "shop-photo", n: null, url: "https://cdn.test/shop.png" }],
  element_map: [{ slug: "shop", name: "Shop", category: "location", photos: [1], videos: [] }],
};

/** The card as the session GET sends it, through the real transform. */
function offer(video: Record<string, unknown> = {}): ActionCard {
  const [card] = transformActionCards([{
    kind: "video_offer", offer_id: OFFER,
    video: {
      prompt: "The colours slowly drift", model: "bytedance/seedance-2.6", aspect: "9:16",
      duration_s: 4, resolution: "720p", sound: true, target: "chat", price_credits: 100, placed_on: [], confirm: false,
      start_frame: { kind: "chat_photo", id: "11111111-2222-3333-4444-555555555555", n: 1, url: "https://cdn.test/p1.jpg" },
      ...video,
    },
  }]) ?? [];
  return card;
}

const generation = (status: string, over: Record<string, unknown> = {}) => ({
  id: "gen-1", status, error_code: null, price_credits: 100, credits_charged: 0, created_at: new Date().toISOString(), ...over,
});

async function mount(card: ActionCard, { readOnly = false, live = true, editing = null as string | null } = {}) {
  const actions: VideoCardActions = { sessionId: "sess-1", reload: vi.fn(), edit: vi.fn(), editing, closeEdit: vi.fn(), compose: vi.fn() };
  const tree = (c: ActionCard) => (
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <VideoOfferLine card={c} postIds={["sp1", "sp2"]} actions={readOnly ? undefined : actions} live={live} />
    </IntlProvider>
  );
  const view = render(tree(card));
  await act(async () => {});
  rerenderLine = (c: ActionCard) => view.rerender(tree(c));
  return actions;
}

/** The same card again as a session reload brings it (the last mount's actions). */
let rerenderLine: (card: ActionCard) => void = () => {};

describe("VideoOfferLine", () => {
  beforeEach(() => {
    resetAiVideoModelsCache();
    gate.creditBalance = 300;
    api.request.mockReset();
    api.poll.mockReset();
    openBuyCredits.mockReset();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });


  describe("a long video's 1080p copy, made in parts", () => {
    const long = (over: Record<string, unknown> = {}) => offer({
      prompt: "", model: "fal-ai/bytedance-upscaler/standard", start_frame: null, resolution: "1080p", duration_s: 32, price_credits: 35,
      reference_videos: [{ kind: "chat_video", id: "clip-1", n: 2, seconds: 32 }], ...over,
    });


    it("short of credits it can't start and offers to buy them; one under way has no button", async () => {
      gate.creditBalance = 10;
      await mount(long());
      expect((await screen.findByTestId("video-offer-upscale") as HTMLButtonElement).disabled).toBe(true);
      expect(screen.getByTestId("video-offer-short")).toBeTruthy();
      cleanup();
      await mount(long({ generation: generation("running") }));
      expect(screen.queryByTestId("video-offer-upscale")).toBeNull();
    });
  });

  it("a post's offer goes on that post's draft, made first when the board card has none", async () => {
    api.request.mockResolvedValue(generation("queued"));
    await mount(offer({ target: "post", session_post_id: "sp2", post_id: null }));
    await waitFor(() => expect(screen.getByTestId("video-offer-where").textContent).toMatch(/^For post 2 · /));
    await act(async () => { fireEvent.click(screen.getByTestId("video-offer-generate")); });
    const [, init] = api.request.mock.calls[0] as [string, { body: Record<string, unknown> }];
    expect(init.body).toMatchObject({ target: "post", post_id: "db-post-9", offer_id: OFFER });
    expect(init.body).not.toHaveProperty("session_id");
  });

  it("a reload mid-make counts from when the video was asked for, before any poll", async () => {
    api.poll.mockReturnValue(new Promise(() => {}));
    const started = new Date(Date.now() - 125_000).toISOString();
    await mount(offer({ generation: { id: "gen-1", status: "running", price_credits: 100, credits_charged: 0, created_at: started } }));
    expect(api.poll).not.toHaveBeenCalled();
    expect(screen.getByTestId("video-offer-running-elapsed").textContent).toBe("2:05");
  });



  it("a moderation refusal offers no blind retry, only Options…", async () => {
    await mount(offer({ generation: { id: "gen-1", status: "failed", error_code: "refused_by_provider", price_credits: 100, credits_charged: 0 } }));
    expect(screen.getByTestId("video-offer-failed").textContent).toContain("The model wouldn't make that video.");
    expect(screen.queryByTestId("video-offer-generate")).toBeNull();
    fireEvent.click(screen.getByTestId("video-offer-options"));
    expect(screen.getByTestId("video-dialog").textContent).toBe("bytedance/seedance-2.6");
  });

  it("Options… opens the window with every reference video the card holds, never only the first", async () => {
    await mount(offer({
      start_frame: null,
      reference_videos: [{ kind: "library", id: "v1", seconds: 5 }, { kind: "chat_video", id: "c2", seconds: 6 }],
      generation: { id: "gen-1", status: "failed", error_code: "refused_by_provider", price_credits: 100, credits_charged: 0 },
    }));
    fireEvent.click(screen.getByTestId("video-offer-options"));
    expect(JSON.parse(screen.getByTestId("video-dialog").dataset.references ?? "[]")).toEqual([
      { id: "v1", kind: "library", url: null, seconds: 5 },
      { id: "c2", kind: "chat_video", url: null, seconds: 6 },
    ]);
  });

  it("a video made from Options… keeps the window open on its made state while the card becomes the result", async () => {
    const actions = await mount(offer());
    fireEvent.click(screen.getByTestId("video-offer-options"));
    const opened = screen.getByTestId("video-dialog").dataset.mount;
    await act(async () => { fireEvent.click(screen.getByTestId("video-dialog-made")); });
    expect(actions.reload).toHaveBeenCalled();
    // The reload brings the made offer: the result card replaces the line, the window stays.
    const made = offer({
      generation: { id: "gen-1", status: "succeeded", price_credits: 100, credits_charged: 50 },
      chat_attachment_id: "att-2", video_n: 2, url: "https://cdn.test/v2.mp4", width: 720, height: 1280,
    });
    rerenderLine(made);
    await act(async () => {});
    expect(screen.getByTestId("action-video-result")).toBeTruthy();
    // The same window, never a fresh one: its made state (player, Download, Done) is kept.
    expect(screen.getByTestId("video-dialog").dataset.mount).toBe(opened);
  });

  // provider_error: at the submit too (OpenRouter's 520).



  it.each([false, true])("over the trial's cap, Generate waits and the card says the trial's words, not the credits' (confirm %s)", async (confirm) => {
    gate.creditBalance = 30;
    trialRefuses.over = 30;
    await mount(offer({ confirm }));
    expect((screen.getByTestId("video-offer-generate") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("trial-note-video").textContent).toBe("100");
    expect(screen.queryByTestId("video-offer-short")).toBeNull();
    trialRefuses.over = Infinity;
  });

  it("a change refused for credits says what it changes, never that it changed, and links to buy credits", async () => {
    gate.creditBalance = 4;
    await mount(offer({
      model: "black-forest-labs/flux-video-edit", start_frame: null, price_credits: 14,
      reference_videos: [{ kind: "chat_video", id: "c1", n: 1, seconds: 3 }],
      generation: { id: "", status: "failed", error_code: "credit_limit", price_credits: 14, credits_charged: 0 },
    }));
    expect(screen.getByTestId("video-offer-change-source").textContent).toMatch(/^Change to /);
    expect(screen.queryByTestId("video-offer-generate")).toBeNull();
    fireEvent.click(screen.getByTestId("video-offer-buy-credits"));
    expect(openBuyCredits).toHaveBeenCalledWith(expect.objectContaining({ neededCredits: 10 }));
    gate.creditBalance = 300;
  });


  it("made, its ⋯ Regenerate types the ask in the composer for their notes and sends nothing", async () => {
    api.poll.mockResolvedValue(generation("succeeded", { credits_charged: 50, reference_videos: [] }));
    const actions = await mount(offer({
      generation: { id: "gen-1", status: "succeeded", price_credits: 100, credits_charged: 50 },
      chat_attachment_id: "att-2", video_n: 2, url: "https://cdn.test/v2.mp4", width: 720, height: 1280,
    }));
    fireEvent.keyDown(screen.getByTestId("video-result-more"), { key: "ArrowDown" });
    await screen.findByRole("menu");
    await act(async () => { fireEvent.click(screen.getByTestId("video-result-menu-regenerate")); });
    expect(actions.compose).toHaveBeenCalledWith(expect.objectContaining({ text: "Regenerate Video 2: ", videoOn: true }));
    expect(api.request).not.toHaveBeenCalled();
  });


  it("Edit turns the prompt into a text box; Cancel restores it and hands focus back to Edit; an edited prompt is what goes", async () => {
    api.request.mockResolvedValue(generation("queued"));
    await mount(offer({ confirm: true, sent_prompt: "Slow push-in on the bowl" }));
    fireEvent.click(screen.getByTestId("video-confirm-edit"));
    const box = screen.getByTestId("video-confirm-prompt-input") as HTMLTextAreaElement;
    expect(document.activeElement).toBe(box);
    fireEvent.change(box, { target: { value: "Something else" } });
    fireEvent.click(screen.getByTestId("video-confirm-cancel"));
    expect(screen.getByTestId("video-offer-prompt").textContent).toBe("Slow push-in on the bowl");
    expect(document.activeElement).toBe(screen.getByTestId("video-confirm-edit"));
    fireEvent.click(screen.getByTestId("video-confirm-edit"));
    fireEvent.change(screen.getByTestId("video-confirm-prompt-input"), { target: { value: "  Orbit around the bowl  " } });
    await act(async () => { fireEvent.click(screen.getByTestId("video-offer-generate")); });
    const [, init] = api.request.mock.calls[0] as [string, { body: Record<string, unknown> }];
    expect(init.body).toMatchObject({ prompt: "Orbit around the bowl", offer_id: OFFER });
    expect(screen.getByTestId("video-offer-prompt").textContent).toBe("Orbit around the bowl");
  });

  it("a logo meant IN the clip is its reference photo, named so, and Generate sends it — never as a frame", async () => {
    api.request.mockResolvedValue(generation("queued"));
    const logo = { kind: "chat_photo", id: "99999999-2222-3333-4444-555555555555", n: 1, url: "https://cdn.test/logo.png" };
    await mount(offer({ confirm: true, sent_prompt: "A cat surfs; the board carries the logo", start_frame: null, reference_photos: [logo] }));
    expect(tiles()).toEqual([`photo:${logo.id}`]);
    expect(screen.getByAltText("Photo 1")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getByTestId("video-offer-generate")); });
    const [, init] = api.request.mock.calls[0] as [string, { body: Record<string, unknown> }];
    expect(init.body).toMatchObject({ prompt: "A cat surfs; the board carries the logo", reference_photos: [{ kind: "chat_photo", id: logo.id }] });
    expect(init.body).not.toHaveProperty("start_frame");
  });


  it("a refused saved character is redrawn alone: no scene photo, place or script rides along", async () => {
    const room = { kind: "chat_photo", id: "99999999-2222-3333-4444-555555555555", n: 3, url: "https://cdn.test/room.png" };
    const emi = { kind: "library", id: "aaaaaaaa-2222-3333-4444-555555555555", n: null, url: "https://cdn.test/emi.png" };
    const actions = await mount(offer({
      confirm: true, sent_prompt: "Emi sits on the sofa", start_frame: null, reference_photos: [room, emi],
      element_map: [{ slug: "emi", name: "emi", category: "character", photos: [2], videos: [] }],
      generation: { id: "gen-1", status: "failed", error_code: "real_person_refused", price_credits: 100, credits_charged: 0 },
    }));
    fireEvent.click(screen.getByTestId("video-offer-draw-person"));
    expect(actions.compose).toHaveBeenCalledWith({
      text: "Redraw @emi as a character on Seedream 5.5: the same look, from a description in words. If I like it, put it in @emi in place of the old picture.",
    });
  });

  it("an element's photo is named by the element, and what is left out says why", async () => {
    const mo = { kind: "library", id: "aaaaaaaa-2222-3333-4444-555555555555", n: null, url: "https://cdn.test/mo.png" };
    await mount(offer({
      confirm: true, sent_prompt: "Mo, the character from reference photo 1, waves", start_frame: null, reference_photos: [mo],
      element_map: [{ slug: "mo", name: "Mo", category: "character", photos: [1], videos: [] }],
      left_out: [{ slug: "cafe", name: "Cafe", kind: "photo", count: 2, reason: "limit" }],
    }));
    expect(screen.getByAltText("Mo")).toBeTruthy();
    expect(screen.getByTestId("video-confirm-left-out").textContent)
      .toBe("Seedance 2.6 takes at most 9 reference photos, so 2 of @cafe's photos are left out.");
  });

  it("a voice's sample is named by its element beside the chat's own audio, and one left out says why", async () => {
    await mount(offer({
      confirm: true, sent_prompt: "Mo speaks", start_frame: null,
      reference_photos: [{ kind: "library", id: "aaaaaaaa-2222-3333-4444-555555555555", n: null, url: "https://cdn.test/mo.png" }],
      reference_audios: [
        { kind: "chat_audio", id: "bbbbbbbb-2222-3333-4444-555555555555", seconds: 8, name: "beat.mp3", n: 2 },
        { kind: "library", id: "cccccccc-2222-3333-4444-555555555555", seconds: 6, name: "maya.mp3", n: null },
      ],
      element_map: [
        { slug: "mo", name: "Mo", category: "character", photos: [1], videos: [] },
        { slug: "maya-voice", name: "Maya voice", category: "voice", photos: [], videos: [], audios: [2] },
      ],
      left_out: [{ slug: "leo-voice", name: "Leo voice", kind: "audio", count: 1, reason: "unread" }],
    }));
    expect(tiles()).toEqual(["audio:bbbbbbbb-2222-3333-4444-555555555555", "element:mo", "element:maya-voice"]);
    const row = screen.getByTestId("video-confirm-references-row").textContent;
    expect(row).toContain("Audio 2");
    expect(row).toContain("Maya voice");
    expect(screen.getByTestId("video-confirm-left-out").textContent)
      .toBe("@leo-voice's voice sample is still being read, so it is left out — try again in a minute.");
  });

  it("a voice the agent put in comes off the card before Generate, and the press sends the rest", async () => {
    api.request.mockResolvedValue(generation("queued"));
    await mount(offer({
      confirm: true, sent_prompt: "Mo speaks", start_frame: null,
      reference_photos: [{ kind: "library", id: "aaaaaaaa-2222-3333-4444-555555555555", n: null, url: "https://cdn.test/mo.png" }],
      reference_audios: [
        { kind: "chat_audio", id: "bbbbbbbb-2222-3333-4444-555555555555", seconds: 8, name: "beat.mp3", n: 2 },
        { kind: "library", id: "cccccccc-2222-3333-4444-555555555555", seconds: 6, name: "maya.mp3", n: null },
      ],
      element_map: [{ slug: "maya-voice", name: "Maya voice", category: "voice", photos: [], videos: [], audios: [2] }],
    }));
    api.refit.mockResolvedValue("Mo speaks to the beat");
    const refit = refitClock();
    fireEvent.click(screen.getByLabelText("Remove Maya voice"));
    // Off with one click, no Edit first: the prompt stops naming it before Generate.
    expect(tiles()).toEqual(["photo:aaaaaaaa-2222-3333-4444-555555555555", "audio:bbbbbbbb-2222-3333-4444-555555555555"]);
    expect((screen.getByTestId("video-offer-generate") as HTMLButtonElement).disabled).toBe(true);
    refit();
    await waitFor(() => expect(screen.getByTestId("video-offer-prompt").textContent).toBe("Mo speaks to the beat"));
    await act(async () => { fireEvent.click(screen.getByTestId("video-offer-generate")); });
    const [, init] = api.request.mock.calls[0] as [string, { body: Record<string, unknown> }];
    expect(init.body.reference_audios).toEqual([{ kind: "chat_audio", id: "bbbbbbbb-2222-3333-4444-555555555555" }]);
    expect(init.body.prompt).toBe("Mo speaks to the beat");
  });

  it("Edit swaps a wrong place for another and adds a character with their voice; the prompt is fitted once, from the card's words", async () => {
    api.request.mockResolvedValue(generation("queued"));
    api.refit.mockResolvedValue("Ann talks in the Cafe (reference photo 1)");
    await mount(offer(shop));
    const refit = refitClock();
    fireEvent.click(screen.getByTestId("video-confirm-edit"));
    expect(tiles()).toEqual(["element:shop"]);
    fireEvent.click(screen.getByTestId("video-confirm-reference-remove"));
    fireEvent.click(screen.getByTestId("pick-cafe"));
    fireEvent.click(screen.getByTestId("pick-ann"));
    expect(tiles()).toEqual(["element:cafe", "element:ann", "element:ann-voice"]);
    expect(screen.getByTestId("video-confirm-fitting").textContent).toContain("Updating the prompt");
    refit();
    await waitFor(() => expect((screen.getByTestId("video-confirm-prompt-input") as HTMLTextAreaElement).value).toContain("Cafe"));
    expect(api.refit).toHaveBeenCalledTimes(1);
    expect(api.refit.mock.calls[0][0]).toMatchObject({ prompt: "A walk in the shop (reference photo 1)", before: { photos: [{ id: "shop-photo" }], elements: [{ slug: "shop" }] } });
    await act(async () => { fireEvent.click(screen.getByTestId("video-offer-generate")); });
    const [, init] = api.request.mock.calls[0] as [string, { body: Record<string, unknown> }];
    expect(init.body).toMatchObject({
      prompt: "Ann talks in the Cafe (reference photo 1)", prompt_as_is: true,
      reference_photos: [{ kind: "library", id: "cafe-photo" }, { kind: "library", id: "ann-photo" }],
      reference_audios: [{ kind: "library", id: "ann-audio" }],
    });
  });

  it("a reference put back brings its words back with no call, and a prompt that could not be fitted says so and still goes", async () => {
    api.refit.mockRejectedValue(new Error("down"));
    api.request.mockResolvedValue(generation("queued"));
    await mount(offer(shop));
    const refit = refitClock();
    fireEvent.click(screen.getByTestId("video-confirm-edit"));
    fireEvent.click(screen.getByTestId("pick-ann-voice"));
    refit();
    await waitFor(() => expect(screen.getByTestId("video-confirm-fitting").textContent).toContain("wasn't updated"));
    fireEvent.click(screen.getByTestId("pick-ann-voice"));
    expect(screen.getByTestId("video-confirm-fitting").textContent).toBe("");
    expect((screen.getByTestId("video-offer-generate") as HTMLButtonElement).disabled).toBe(false);
    expect(api.refit).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId("video-confirm-cancel"));
    expect(tiles()).toEqual(["element:shop"]);
  });

  /** A copy of a clip with the user's own hero, on a model that follows clips. */
  const COPY = {
    confirm: true, sent_prompt: "Follow reference video 1. Change only the woman: Ann.", start_frame: null, model: "alibaba/happywan",
    duration_s: 4, price_credits: 120,
    reference_photos: [{ kind: "library", id: "ann-photo", n: null, url: "https://cdn.test/ann.png" }],
    reference_videos: [{ kind: "library", id: "clip", seconds: 4, n: null, url: "https://cdn.test/clip.mp4" }],
    element_map: [{ slug: "ann", name: "Ann", category: "character", photos: [1], videos: [] }],
  };

  it("a part's card says which part its price is for; a whole video's says none", async () => {
    await mount(offer({ ...COPY, series: { title: "Week 13", part: 1, of: 3 } }));
    expect(screen.getByTestId("video-confirm-part").textContent).toBe("Part 1 of 3");
    cleanup();
    await mount(offer(COPY));
    expect(screen.queryByTestId("video-confirm-part")).toBeNull();
  });

  it("the clip a copy follows is seen and opened; taken off, the card says it is no copy, its prompt and price follow", async () => {
    api.request.mockResolvedValue(generation("queued"));
    api.refit.mockResolvedValue("Ann answers a call at a desk");
    await mount(offer(COPY));
    expect(tiles()).toEqual(["video:clip", "element:ann"]);
    expect(screen.getByLabelText("Reference video", { selector: "video" }).getAttribute("src")).toContain("https://cdn.test/clip.mp4");
    fireEvent.click(screen.getByLabelText("Open Reference video"));
    expect(screen.getByTestId("media-viewer")).toBeTruthy();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    expect(screen.getByTestId("video-offer-generate").textContent).toContain("120");
    expect(screen.getByTestId("video-confirm-clip-price").textContent).toMatch(/adds 40 credits\. .*up to 80 credits/);
    const refit = refitClock();
    fireEvent.click(screen.getByLabelText("Remove Reference video"));
    expect(screen.queryByTestId("video-confirm-clip-price")).toBeNull();
    expect(screen.getByTestId("video-confirm-not-a-copy")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByTestId("video-confirm-reference-add"));
    expect(screen.getByTestId("video-offer-generate").textContent).toContain("80");
    refit();
    await waitFor(() => expect(screen.getByTestId("video-offer-prompt").textContent).toBe("Ann answers a call at a desk"));
    await act(async () => { fireEvent.click(screen.getByTestId("video-offer-generate")); });
    const [, init] = api.request.mock.calls[0] as [string, { body: Record<string, unknown> }];
    expect(init.body).toMatchObject({ prompt: "Ann answers a call at a desk", reference_photos: [{ kind: "library", id: "ann-photo" }], offer_id: OFFER });
    expect(init.body).not.toHaveProperty("reference_videos");
    expect(init.body).not.toHaveProperty("card_session_id");
  });

  it("another model from the chip: what it can't take is faded, said and not sent, and the prompt is fitted to the rest", async () => {
    api.request.mockResolvedValue(generation("queued"));
    api.refit.mockResolvedValue("Ann answers a call");
    await mount(offer(COPY));
    const refit = refitClock();
    fireEvent.click(screen.getByTestId("video-confirm-model"));
    fireEvent.click(screen.getByTestId("settings-pick-seedance"));
    expect(screen.getAllByTestId("video-confirm-reference").map((t) => t.dataset.used)).toEqual(["false", "true"]);
    expect(screen.getByTestId("video-confirm-not-a-copy")).toBeTruthy(); // the one line about the clip
    expect(screen.queryByTestId("video-confirm-left-out")).toBeNull();
    refit();
    await waitFor(() => expect(screen.getByTestId("video-offer-prompt").textContent).toBe("Ann answers a call"));
    expect(api.refit.mock.calls[0][0]).toMatchObject({ model: "bytedance/seedance-2.6", before: { videos: [{ id: "clip" }] }, after: { videos: [] } });
    await act(async () => { fireEvent.click(screen.getByTestId("video-offer-generate")); });
    const [, init] = api.request.mock.calls[0] as [string, { body: Record<string, unknown> }];
    expect(init.body).toMatchObject({ model: "bytedance/seedance-2.6" });
    expect(init.body).not.toHaveProperty("reference_videos");
  });

  it("Done leaves the text box with the words written, the card's other changes kept", async () => {
    await mount(offer(COPY));
    fireEvent.click(screen.getByTestId("video-confirm-edit"));
    fireEvent.change(screen.getByTestId("video-confirm-prompt-input"), { target: { value: "Ann waves" } });
    fireEvent.click(screen.getByTestId("video-confirm-done"));
    expect(screen.getByTestId("video-offer-prompt").textContent).toBe("Ann waves");
    expect(document.activeElement).toBe(screen.getByTestId("video-confirm-edit"));
  });

  it("while it is made the files stay in sight and nothing on the card changes", async () => {
    await mount(offer({ ...COPY, generation: { id: "gen-1", status: "running", price_credits: 120, credits_charged: 0, created_at: new Date().toISOString() } }));
    expect(tiles()).toEqual(["video:clip", "element:ann"]);
    for (const id of ["video-confirm-reference-remove", "video-confirm-reference-add", "video-confirm-model", "video-confirm-edit"]) expect(screen.queryByTestId(id)).toBeNull();
    expect(screen.getAllByTestId("video-confirm-reference-open")).toHaveLength(2);
  });

  it("a made video's Edit opens its card again with the original clip and prompt, never the copy; Generate asks for a card of its own", async () => {
    api.request.mockResolvedValue(generation("queued", { id: "gen-2" }));
    const actions = await mount(offer({
      ...COPY, generation: { id: "gen-1", status: "succeeded", price_credits: 120, credits_charged: 120 },
      chat_attachment_id: "made-1", video_n: 3, url: "https://cdn.test/made.mp4",
      reference_photos: [...COPY.reference_photos, { kind: "library", id: "gone", n: null, url: null }],
    }), { editing: "made-1" });
    expect(screen.getByLabelText("New version of Video 3")).toBeTruthy();
    expect(tiles()).toEqual(["video:clip", "element:ann"]);
    expect(screen.getByTestId("video-confirm-left-out").textContent).toBe("1 file it was made from is gone and was left out.");
    expect(screen.getByTestId("video-offer-prompt").textContent).toBe(COPY.sent_prompt);
    await act(async () => { fireEvent.click(screen.getByTestId("video-offer-generate")); });
    const [, init] = api.request.mock.calls[0] as [string, { body: Record<string, unknown> }];
    expect(init.body).toMatchObject({
      prompt: COPY.sent_prompt, prompt_as_is: true, card_session_id: "sess-1", reference_videos: [{ kind: "library", id: "clip" }],
      reference_photos: [{ kind: "library", id: "ann-photo" }],
    });
    expect(init.body).not.toHaveProperty("offer_id");
    expect(actions.closeEdit).toHaveBeenCalled();
    expect(actions.reload).toHaveBeenCalled();
  });

  it("a clip that starts on a photo takes no references until that photo is taken off", async () => {
    await mount(offer({ confirm: true, sent_prompt: "It drifts" }));
    expect(tiles()).toEqual(["frame:start"]);
    expect(screen.queryByTestId("video-confirm-reference-add")).toBeNull();
    fireEvent.click(screen.getByLabelText("Remove Starts from Photo 1"));
    expect(screen.getByTestId("video-confirm-reference-add")).toBeTruthy();
  });


  it("a start over the hourly limit names when the next one can start, on the card read back too (MEDIA-08)", async () => {
    const at = new Date(Date.now() + 40 * 60_000);
    const time = new Intl.DateTimeFormat("en", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" }).format(at);
    await mount(offer({ generation: { id: "", status: "failed", error_code: "rate_limited", price_credits: 20, credits_charged: 0, retry_at: at.toISOString() } }));
    expect(screen.getByTestId("video-offer-failed")).toHaveTextContent(`try again at ${time}`);
  });

  it("a press past the running limit names it as the most, not as what is running (MEDIA-13)", async () => {
    api.request.mockRejectedValueOnce(new ApiError(429, { code: "too_many_running" }, { body: { code: "too_many_running", limit: 4 } }));
    await mount(offer());
    await act(async () => { fireEvent.click(screen.getByTestId("video-offer-generate")); });
    expect(await screen.findByTestId("video-offer-failed")).toHaveTextContent("4 videos at once is the most.");
  });


  it.each([
    ["reference_photo_not_supported", "This model can't put a photo into the scene. Pick a way below.", "Pick a model that takes reference photos"],
    ["frame_with_references", "A video can't start on a photo and also put photos into the scene. Pick a way below.", "Remove one and try again"],
  ])("points to the two ways only where the card offers them: %s", async (code, choice, plain) => {
    const refused = offer({
      reference_photos: [{ kind: "library", id: "shop-photo", n: null, url: "https://cdn.test/shop.png" }],
      generation: { id: "", status: "failed", error_code: code, price_credits: 100, credits_charged: 0 },
    });
    await mount(refused);
    expect(screen.getByTestId("video-offer-choice")).toBeTruthy();
    expect(screen.getByTestId("video-offer-failed").textContent).toBe(choice);
    cleanup();
    await mount(refused, { readOnly: true });
    expect(screen.queryByTestId("video-offer-choice")).toBeNull();
    expect(screen.getByTestId("video-offer-failed").textContent).toContain(plain);
  });

  it("read-only, or an older reply's offer, starts nothing", async () => {
    await mount(offer(), { readOnly: true });
    expect(screen.queryByTestId("video-offer-generate")).toBeNull();
    expect(screen.queryByTestId("video-offer-options")).toBeNull();
    cleanup();
    await mount(offer(), { live: false });
    expect(screen.queryByTestId("video-offer-generate")).toBeNull();
  });
});
