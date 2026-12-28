/** A chat offer's "Options…" window spends the offer once. Its first Generate sends the card's
 * `offer_id` (the server answers that offer's live or made video, never a second paid one); once a video of the
 * offer is made there, "Edit settings & regenerate" and its Generate send none — a new video of its own, made with
 * the edited words, never the old clip answered back. A window opened after the made video sends none either. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { transformActionCards } from "@/services/actionCards";

const prices = { "720p": { "9:16": { 4: { on: 40, off: 40 } } } };
const CATALOGUE = {
  models: [{
    id: "x-ai/grok-imagine-video-1.5-lite", label: "Grok Imagine Lite", summary: "", badges: [], aspects: ["9:16"], durations: [4],
    ui_durations: [], resolutions: ["720p"], sound: "optional", frames: ["first_frame"], people_ok: true,
    defaults: { aspect: "9:16", duration: 4, resolution: "720p", sound: true }, prices, photo_extra: null,
  }],
  default_model: "x-ai/grok-imagine-video-1.5-lite",
};

const api = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("@/services/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/api")>()),
  apiRequest: (path: string, init: unknown) => api.request(path, init),
}));
vi.mock("@/services/posts", () => ({ createSessionShadow: vi.fn(async () => ({ db_post_id: "db-post-9" })) }));
vi.mock("@/services/usage", () => ({ notifyCreditsSpent: vi.fn() }));
vi.mock("@/lib/reportClientError", () => ({ reportClientError: vi.fn() }));
vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }));
vi.mock("@/contexts/CalendarGateContext", () => ({ useOptionalCalendarGate: () => ({ creditBalance: 300 }) }));
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits: vi.fn() })));
vi.mock("@/components/skills/useDialogSkills", () => ({
  useDialogSkills: () => ({ chosenIds: [], markUsed: vi.fn() }),
}));
// The window's own parts, not under test: the prompt bar shows only its action (Generate).
vi.mock("@/components/media/VideoPromptBar", () => ({
  VideoPromptBar: ({ action }: { action: React.ReactNode }) => <div>{action}</div>,
}));
vi.mock("@/components/media/VideoChips", () => ({ VideoSettingsSections: () => null }));

import { resetAiVideoModelsCache } from "@/components/media/useAiVideoGeneration";

import { newestVideoOffers, useVideoCardDialog, videoMakingProps, type VideoCardActions } from "./videoCardParts";
import { fromPoll } from "./videoCardRun";

const OFFER = "7f0c2a9e-1b3d-4e5f-8a6b-9c0d1e2f3a4b";

const [CARD] = transformActionCards([{
  kind: "video_offer", offer_id: OFFER,
  video: {
    prompt: "The colours slowly drift", model: "x-ai/grok-imagine-video-1.5-lite", aspect: "9:16",
    duration_s: 4, resolution: "720p", sound: true, target: "chat", price_credits: 40, placed_on: [], confirm: false,
    start_frame: null,
  },
}]) ?? [];

function Host({ actions }: { actions: VideoCardActions }) {
  const { openDialog, dialog } = useVideoCardDialog({
    video: CARD.video!, actions, offerId: CARD.offerId, source: "chat_offer",
  });
  return (
    <>
      <button type="button" data-testid="options" onClick={openDialog}>Options…</button>
      {dialog}
    </>
  );
}

const made = (id: string, prompt: string) => ({
  id, status: "succeeded", error_code: null, model: "x-ai/grok-imagine-video-1.5-lite", prompt,
  aspect: "9:16", duration_s: 4, resolution: "720p", sound: true, target: "chat", price_credits: 40,
  credits_charged: 40, offer_id: null, video: null, media: null, placed: null, created_at: new Date().toISOString(),
});

/** The bodies of every POST /api/videos/generate. */
const starts = () => api.request.mock.calls
  .filter(([path]) => path === "/api/videos/generate")
  .map(([, init]) => (init as { body: Record<string, unknown> }).body);

describe("a chat offer's Options… window", () => {
  beforeEach(() => {
    resetAiVideoModelsCache();
    api.request.mockReset();
    let n = 0;
    api.request.mockImplementation(async (path: string, init?: { body?: { prompt?: string } }) => {
      if (path === "/api/videos/models") return CATALOGUE;
      if (path === "/api/videos/generate") return made(`gen-${++n}`, init?.body?.prompt ?? "");
      throw new Error(`unexpected ${path}`);
    });
  });
  afterEach(cleanup);

  it("spends the offer on its first Generate; Edit settings & regenerate then sends no offer_id", async () => {
    const actions: VideoCardActions = { sessionId: "sess-1", reload: vi.fn(), edit: vi.fn() };
    render(<IntlProvider locale="en" messages={enMessages} timeZone="UTC"><Host actions={actions} /></IntlProvider>);
    fireEvent.click(screen.getByTestId("options"));
    await waitFor(() => expect(screen.getByTestId("ai-video-generate")).not.toBeDisabled());

    fireEvent.click(screen.getByTestId("ai-video-generate"));
    await screen.findByTestId("ai-video-result");
    expect(starts()).toHaveLength(1);
    expect(starts()[0]).toMatchObject({ offer_id: OFFER, session_id: "sess-1", target: "chat" });

    fireEvent.click(screen.getByTestId("ai-video-edit"));
    await waitFor(() => expect(screen.getByTestId("ai-video-generate")).not.toBeDisabled());
    fireEvent.click(screen.getByTestId("ai-video-generate"));
    await screen.findByTestId("ai-video-result");
    expect(starts()).toHaveLength(2);
    expect(starts()[1]).not.toHaveProperty("offer_id");
    expect(starts()[1]).toMatchObject({ session_id: "sess-1", target: "chat" });
    expect(starts()[1].idempotency_key).not.toBe(starts()[0].idempotency_key);
  });

  it("a failed video leaves the offer unspent: the next Generate tries it again with its offer_id", async () => {
    api.request.mockImplementation(async (path: string) => {
      if (path === "/api/videos/models") return CATALOGUE;
      if (path === "/api/videos/generate") return { ...made("gen-f", ""), status: "failed", error_code: "provider_failed", credits_charged: 0 };
      throw new Error(`unexpected ${path}`);
    });
    const actions: VideoCardActions = { sessionId: "sess-1", reload: vi.fn(), edit: vi.fn() };
    render(<IntlProvider locale="en" messages={enMessages} timeZone="UTC"><Host actions={actions} /></IntlProvider>);
    fireEvent.click(screen.getByTestId("options"));
    await waitFor(() => expect(screen.getByTestId("ai-video-generate")).not.toBeDisabled());
    fireEvent.click(screen.getByTestId("ai-video-generate"));
    await waitFor(() => expect(starts()).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId("ai-video-generate")).not.toBeDisabled());
    fireEvent.click(screen.getByTestId("ai-video-generate"));
    await waitFor(() => expect(starts()).toHaveLength(2));
    expect(starts().map((b) => b.offer_id)).toEqual([OFFER, OFFER]);
  });

  it("a window opened again after the offer's video was made sends no offer_id", async () => {
    const actions: VideoCardActions = { sessionId: "sess-1", reload: vi.fn(), edit: vi.fn() };
    render(<IntlProvider locale="en" messages={enMessages} timeZone="UTC"><Host actions={actions} /></IntlProvider>);
    fireEvent.click(screen.getByTestId("options"));
    await waitFor(() => expect(screen.getByTestId("ai-video-generate")).not.toBeDisabled());
    fireEvent.click(screen.getByTestId("ai-video-generate"));
    await screen.findByTestId("ai-video-result");
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await act(async () => {});

    fireEvent.click(screen.getByTestId("options"));
    await waitFor(() => expect(screen.getByTestId("ai-video-generate")).not.toBeDisabled());
    fireEvent.click(screen.getByTestId("ai-video-generate"));
    await waitFor(() => expect(starts()).toHaveLength(2));
    expect(starts()[0]).toMatchObject({ offer_id: OFFER });
    expect(starts()[1]).not.toHaveProperty("offer_id");
  });
});

describe("the making line's model", () => {
  const SEEDANCE = { ...CATALOGUE.models[0], id: "bytedance/seedance-2.6", label: "Seedance 2.6" };
  const catalogue = { ...CATALOGUE, models: [...CATALOGUE.models, SEEDANCE] } as never;

  it("names the model the press started, never the offer's first choice", () => {
    const offer = { ...CARD.video!, model: SEEDANCE.id };
    const started = fromPoll({ ...made("gen-9", "x"), status: "queued", model: "x-ai/grok-imagine-video-1.5-lite" } as never);
    expect(videoMakingProps(offer, started, catalogue).model).toBe("Grok Imagine Lite");
    // A generation read from the session names none: the card's own model (the server's card says what was made).
    expect(videoMakingProps(offer, { id: "gen-9", status: "running" }, catalogue).model).toBe("Seedance 2.6");
  });
});

it("keeps the newest checked offer and each part's newest one live after later replies", () => {
  const offer = (offerId: string, video: object) => ({ ...CARD, offerId, video: { ...CARD.video!, ...video } });
  const part = (n: number) => ({ confirm: true, series: { title: "Trip", part: n } as never });
  const live = newestVideoOffers([
    { cards: [offer("part-1-old", part(1)), offer("part-2", part(2))] },
    { cards: [offer("part-1", part(1))] },
    { cards: [offer("replaced", { confirm: true })] },
    { cards: [offer("checked", { confirm: true })] },
    { cards: [offer("cheap", { confirm: false })] },
    { cards: [] },
  ]);
  expect([...live].sort()).toEqual(["checked", "part-1", "part-2"]);
});
