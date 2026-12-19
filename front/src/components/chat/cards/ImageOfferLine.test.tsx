/** A reply's image offer: it shows what it will make — the prompt, its
 * photos, where, the model — and never generates itself: Generate sends the image turn
 * with the card's request (a new key per press, the card's offer), Options… is the image
 * settings (model, shape, where ) that Generate then uses; read-only and
 * short-of-credits users cannot start one. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { transformActionCards } from "@/services/actionCards";
import { ApiError } from "@/services/apiError";
import type { ActionCard } from "@/types/session";

vi.mock("@/services/aiImages", () => ({
  MATCH_ASPECT: "match",
  getAiImageModels: vi.fn(async () => ({
    models: [
      { id: "google/gemini-nano-banana-3", label: "Nano Banana 3", price_credits: 14, price_credits_with_photos: 14, max_references: 3, match_aspects: [] },
      { id: "openai/gpt-image-2.6-flare", label: "GPT Image 2.6", price_credits: 20, price_credits_with_photos: 26, max_references: 3, match_aspects: [] },
    ],
    default_model: "google/gemini-nano-banana-3", aspects: ["1:1", "4:5", "16:9"], match_aspects: [], prompt_max: 2000,
  })),
}));
vi.mock("@/lib/reportClientError", () => ({ reportClientError: vi.fn() }));
const gate = { creditBalance: 200 as number | "unlimited" | null };
vi.mock("@/contexts/CalendarGateContext", () => ({ useOptionalCalendarGate: () => gate }));
const openBuyCredits = vi.fn();
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits })));

const kit = vi.hoisted(() => ({ items: [] as unknown[], isLoading: false, loaded: true, failed: false }));
vi.mock("@/hooks/useElements", () => ({
  useElements: ({ enabled }: { enabled: boolean }) => (enabled ? { ...kit } : { items: [], isLoading: false, loaded: false, failed: false }),
}));

import { hintOf } from "@/test/support/hint";

import { ImageOfferLine, type ImageOfferActions } from "./ImageOfferLine";
import { imageOfferTurn } from "./imageOfferTurns";
import { ChatPostsProvider } from "@/components/chat/attachments/ChatPostsContext";
import type { SessionPost } from "@/types/session";

const OFFER = "0000010a-0000-4000-8000-00000000010a";
const POSTS = ["sp1", "sp2"];

const offer = (over: Partial<ActionCard> = {}): ActionCard => ({
  kind: "image_offer", action: null, code: null, postId: null, sessionPostId: null, scheduledPostIds: [],
  connectionIds: [], at: null, nextAllowedAt: null, focus: null, rangeFrom: null, rangeTo: null, issues: [],
  prompt: "A cozy coffee shop at night", model: "google/gemini-nano-banana-3", priceCredits: 14,
  offerId: OFFER, aspect: "1:1", references: [], target: { kind: "chat" }, replaceMediaId: null, ...over,
});

const boardPost = (id: string, text: string): SessionPost => ({
  id, post: text, parts: null, isThread: false, createdAt: "2026-11-17T10:00:00Z", updatedAt: "2026-11-17T10:00:00Z",
  archivedAt: null, parentId: null, model: null, dbPostId: null, topicTag: null, communityId: null,
  shareWithFollowers: false, isGhost: false, socialConnectionId: null,
});
const BOARD = [boardPost("sp1", "Morning coffee rituals"), boardPost("sp2", "Our new office")];

async function mount(card: ActionCard, { readOnly = false, generate = vi.fn<ImageOfferActions["generate"]>(async () => {}) } = {}) {
  const actions: ImageOfferActions = { generate };
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <ChatPostsProvider enabled sessionId="s1" posts={BOARD} messages={[]} busy={false} onAttached={vi.fn()}>
        <ImageOfferLine card={card} postIds={POSTS} actions={readOnly ? undefined : actions} />
      </ChatPostsProvider>
    </IntlProvider>,
  );
  // The model's name arrives after the first paint.
  await act(async () => {});
  return actions;
}

const button = () => screen.getByTestId("image-offer-generate");
const where = () => screen.getByTestId("image-offer-where").textContent;

describe("ImageOfferLine", () => {
  beforeEach(() => {
    gate.creditBalance = 200;
    openBuyCredits.mockReset();
  });

  it("a free image offer remains usable at a negative balance", async () => {
    gate.creditBalance = -5;
    const card = offer({ priceCredits: 0 });
    const actions = await mount(card);
    expect(button()).toBeEnabled();
    await act(async () => { fireEvent.click(button()); });
    expect(actions.generate).toHaveBeenCalledWith(card, {});
    expect(screen.queryByTestId("image-offer-buy-credits")).toBeNull();
  });






  it("shows its photos by number, and the post it replaces an image on", async () => {
    await mount(offer({
      target: { kind: "post", sessionPostId: "sp2" }, replaceMediaId: "m5", aspect: "match",
      references: [
        { kind: "chat_photo", id: "c3", n: 3, url: "https://cdn.test/c3.jpg" },
        { kind: "post_media", id: "m5", n: null, url: "https://cdn.test/m5.jpg" },
      ],
    }));
    const photos = screen.getAllByTestId("image-offer-photo");
    expect(photos.map((li) => li.querySelector("img")?.getAttribute("alt"))).toEqual(["Photo 3", "Image from post 2"]);
    await waitFor(() => expect(where()).toBe("Post 2 · replaces its current image · Nano Banana 3 · Like the photo"));
  });

  it("names which of the post's images it replaces when the post has several", async () => {
    await mount(offer({ target: { kind: "post", sessionPostId: "sp2" }, replaceMediaId: "m5", replacePlace: { index: 2, count: 3 } }));
    await waitFor(() => expect(where()).toBe("Post 2 · replaces image 2 of 3 · Nano Banana 3 · Square 1:1"));
  });

  it("an older card without a target goes on its post", async () => {
    await mount(offer({ target: undefined, sessionPostId: "sp1", aspect: undefined }));
    expect(where()).toBe("For post 1 · Nano Banana 3");
    expect(button()).toBeTruthy();
  });

  it("whose post is no longer on the board cannot be generated as is", async () => {
    await mount(offer({ target: { kind: "post", sessionPostId: "gone" } }));
    expect(where()).toContain("For a post that's no longer in this chat");
    expect(screen.queryByTestId("image-offer-generate")).toBeNull();
    expect(screen.getByTestId("image-offer-options")).toBeTruthy();
  });

  it("says a refused press and keeps Generate", async () => {
    const generate = vi.fn(async () => {
      throw new ApiError(422, { detail: "gone", code: "image_target_unavailable" }, { body: { detail: "gone", code: "image_target_unavailable" } });
    });
    await mount(offer(), { generate });
    await act(async () => {
      fireEvent.click(button());
    });
    expect(screen.getByTestId("image-offer-failed").textContent).toMatch(/no longer in this chat/);
    expect(button()).toHaveProperty("disabled", false);
  });


  it("a click still drawing shows it, with no Generate", async () => {
    await mount(offer({ generation: { id: "g1", status: "running", errorCode: null, creditsCharged: 0, imageUrl: null } }));
    expect(screen.getByTestId("image-offer-sent")).toBeTruthy();
    expect(screen.queryByTestId("image-offer-generate")).toBeNull();
  });



  it("offers nothing to press to a read-only viewer", async () => {
    await mount(offer(), { readOnly: true });
    expect(screen.queryByTestId("image-offer-generate")).toBeNull();
    expect(screen.queryByTestId("image-offer-options")).toBeNull();
  });

});

describe("an image offer's request", () => {
  it("Generate is the image turn with the card's fields: its offer, a new key per press, the post by its session id", async () => {
    const card = offer({
      target: { kind: "post", sessionPostId: "sp2" }, replaceMediaId: "m5", aspect: "match",
      references: [{ kind: "chat_photo", id: "c3", n: 3, url: "u" }],
    });
    const first = imageOfferTurn(card)!;
    expect(first).toMatchObject({
      prompt: "A cozy coffee shop at night", model: "google/gemini-nano-banana-3", aspect: "match",
      references: [{ kind: "chat_photo", id: "c3" }], target: { kind: "post", postId: "sp2" },
      replaceMediaId: "m5", offerId: OFFER, source: "offer_card",
    });
    expect(imageOfferTurn(card)!.idempotencyKey).not.toBe(first.idempotencyKey);
    // Options… keeping its post keeps the replace.
    expect(imageOfferTurn(card, { aspect: "1:1" })).toMatchObject({ replaceMediaId: "m5", aspect: "1:1", source: "offer_options" });
    // An older card: its post, the square shape; one without a model has no one-click turn.
    expect(imageOfferTurn(offer({ target: undefined, sessionPostId: "sp1", aspect: undefined }))!)
      .toMatchObject({ target: { kind: "post", postId: "sp1" }, aspect: "1:1", replaceMediaId: null });
    expect(imageOfferTurn(offer({ model: undefined }))).toBeNull();
  });

  it("is mapped from the payload; an older card has no target", async () => {
    const [mapped, old] = transformActionCards([
      {
        kind: "image_offer", session_post_id: "sp2", prompt: "A nook", offer_id: OFFER, model: "m", price_credits: 14,
        aspect: "match", resolution: "2K", target: { kind: "post", session_post_id: "sp2" }, replace_media_id: "m5",
        replace_place: { index: 2, count: 3 },
        references: [{ kind: "chat_photo", id: "c3", n: 3, url: "u" }],
        generation: { id: "g1", status: "succeeded", error_code: null, credits_charged: 11, image_url: "https://cdn.test/m1.jpg" },
      },
      { kind: "image_offer", session_post_id: "p1", prompt: "A nook" },
    ])!;
    expect(mapped).toMatchObject({
      model: "m", priceCredits: 14, offerId: OFFER, aspect: "match", resolution: "2K", target: { kind: "post", sessionPostId: "sp2" },
      replaceMediaId: "m5", replacePlace: { index: 2, count: 3 }, references: [{ kind: "chat_photo", id: "c3", n: 3, url: "u" }],
      generation: { id: "g1", status: "succeeded", errorCode: null, creditsCharged: 11, imageUrl: "https://cdn.test/m1.jpg" },
    });
    expect(old).toMatchObject({ target: null, references: [], replaceMediaId: null });
    expect(old.generation).toBeUndefined();
  });
});
