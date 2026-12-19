/** A carousel's slides in chat: the slide cards of one deck are one strip — numbered,
 * where the deck is, what it cost — and a pressed slide offers its own Edit, Regenerate and Download;
 * a deck refused whole names its slides and offers no single-image Try again; the chip counts the slides. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { transformActionCards, type BackendActionCard } from "@/services/actionCards";
import type { ActionCard } from "@/types/session";

const gate = { creditBalance: 10 as number | null };
vi.mock("@/contexts/CalendarGateContext", () => ({ useOptionalCalendarGate: () => gate }));
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits: vi.fn() })));

import { drawingAspect, getToolInfo } from "../toolInfo";
import { slideRetryPlace } from "./CarouselStrip";
import type { ImageCardActions } from "./ImageResultCard";
import { imageCardRetryTurn } from "./imageCardTurns";
import { StudioActionCards } from "./StudioActionCards";

function slide(n: number, over: Partial<BackendActionCard> = {}): BackendActionCard {
  return {
    kind: "image",
    generation: { id: `g${n}`, status: "succeeded", error_code: null, credits_charged: 7, image_url: `https://cdn.test/s${n}.jpg` },
    chat_photo_id: `cp${n}`, photo_n: n, prompt: `Draw exactly these words ${n}`, model: "google/gemini-nano-banana-3",
    aspect: "4:5", price_credits: 7, placed: { session_post_id: "sp1", number: 1, media_id: `m${n}` },
    carousel_id: "deck1", slide: n, carousel_post_id: "sp1",
    ...over,
  } as BackendActionCard;
}

function mount(cards: ActionCard[]) {
  const actions: ImageCardActions = { edit: vi.fn(), regenerate: vi.fn(), retry: vi.fn(), writePost: vi.fn() };
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <StudioActionCards
        cards={cards} accounts={[]} latest cancelled={new Set()} scheduledAt={new Map()}
        onOpenReceipt={vi.fn()} onOpenPlan={vi.fn()} onCancel={vi.fn()} onScheduleAt={vi.fn()}
        imageActions={actions} postCount={1}
      />
    </IntlProvider>,
  );
  return actions;
}

afterEach(cleanup);

describe("carousel strip", () => {

  it("a pressed slide offers its own Edit, Regenerate and Download", () => {
    const actions = mount(transformActionCards([slide(1), slide(2)])!);
    expect(screen.queryByTestId("carousel-strip-actions")).toBeNull();
    fireEvent.click(screen.getAllByTestId("carousel-strip-slide")[1]);
    fireEvent.click(screen.getByTestId("carousel-strip-regenerate"));
    expect(actions.regenerate).toHaveBeenCalledWith(expect.objectContaining({ slide: 2, chatPhotoId: "cp2" }));
    fireEvent.click(screen.getByTestId("carousel-strip-edit"));
    expect(actions.edit).toHaveBeenCalledWith(expect.objectContaining({ slide: 2 }));
  });

  it("says how many are on the post when some are not", () => {
    mount(transformActionCards([slide(1), slide(2, { placed: null, reason_code: "post_full" })])!);
    expect(screen.getByTestId("carousel-strip-where").textContent).toBe("2 slides · 1 of 2 on post 1");
  });

  it("ordinary image cards keep their own cards", () => {
    mount(transformActionCards([slide(1, { carousel_id: null, slide: null }), slide(2, { carousel_id: null, slide: null })])!);
    expect(screen.queryByTestId("action-carousel-strip")).toBeNull();
    expect(screen.getAllByTestId("action-image-result")).toHaveLength(2);
  });

  it("a deck refused whole names its slides and offers Buy credits, never one slide's Try again", () => {
    mount(transformActionCards([{
      kind: "image", prompt: "cover", model: "google/gemini-nano-banana-3", price_credits: 35, aspect: "4:5",
      reason_code: "credit_limit", carousel_id: "deck1", carousel_post_id: "sp1", slides: 5,
      target: { kind: "post", session_post_id: "sp1" },
    } as BackendActionCard])!);
    expect(screen.getByTestId("image-result-refused").textContent).toContain("the 5 slides need");
    expect(screen.getByTestId("image-result-buy-credits")).toBeTruthy();
    expect(screen.queryByTestId("image-result-retry")).toBeNull();
  });

  it("a failed slide's Try again goes back at its place on the deck's post, as that slide", () => {
    const failed = { generation: { id: "g2", status: "failed", error_code: "provider_error", credits_charged: 0, image_url: null }, chat_photo_id: null, placed: null } as Partial<BackendActionCard>;
    const actions = mount(transformActionCards([slide(1), slide(2, failed), slide(3), slide(4)])!);
    fireEvent.click(screen.getAllByTestId("carousel-strip-slide")[1]);
    fireEvent.click(screen.getByTestId("carousel-strip-retry"));
    const place = { beforeMediaId: "m3", slideOf: "g2" };
    expect(actions.retry).toHaveBeenCalledWith(expect.objectContaining({ slide: 2 }), undefined, place);

    const card = transformActionCards([slide(2, failed)])![0];
    const turn = imageCardRetryTurn(card, { kind: "post", postId: "sp1" }, undefined, place)!;
    expect(turn).toMatchObject({ beforeMediaId: "m3", slideOf: "g2", target: { kind: "post", postId: "sp1" } });
    expect(turn.replaceMediaId).toBeUndefined();
    // Somewhere else than the deck's post: no place on it, still that slide.
    const elsewhere = imageCardRetryTurn(card, { kind: "chat" }, undefined, place)!;
    expect(elsewhere.beforeMediaId).toBeUndefined();
    expect(elsewhere.slideOf).toBe("g2");
  });

  it("the last slide failed, or the next one is off the post: no place, it goes last", () => {
    const cards = transformActionCards([slide(1), slide(2), slide(3, { placed: null })])!;
    expect(slideRetryPlace(cards, cards[2])).toEqual({ beforeMediaId: null, slideOf: "g3" });
    expect(slideRetryPlace(cards, cards[1])).toEqual({ beforeMediaId: null, slideOf: "g2" });
    expect(slideRetryPlace(cards, cards[0])).toEqual({ beforeMediaId: "m2", slideOf: "g1" });
  });

  it("shows the deck as it stands on its post: a redo's image in its slide's place, the post's order", () => {
    const actions = mount(transformActionCards([
      slide(1, { slide_now: { media_id: "m1", position: 1, chat_photo_id: "cp1", photo_n: 1, image_url: "https://cdn.test/s1.jpg" } }),
      slide(2, { placed: null, replaced_on: { session_post_id: "sp1", number: 1 },
        slide_now: { media_id: "m9", position: 0, chat_photo_id: "cp9", photo_n: 9, image_url: "https://cdn.test/redo.jpg" } }),
    ])!);
    const tiles = screen.getAllByTestId("carousel-strip-slide");
    expect(tiles.map((t) => t.querySelector("img")?.getAttribute("src"))).toEqual(["https://cdn.test/redo.jpg", "https://cdn.test/s1.jpg"]);
    expect(tiles.map((t) => t.getAttribute("aria-label"))).toEqual(["Slide 1", "Slide 2"]);
    expect(screen.getByTestId("carousel-strip-where").textContent).toBe("2 slides · On post 1");
    // Its Regenerate takes the place of the image there now, never adds one.
    fireEvent.click(tiles[0]);
    fireEvent.click(screen.getByTestId("carousel-strip-regenerate"));
    expect(actions.regenerate).toHaveBeenCalledWith(expect.objectContaining({ slide: 2, chatPhotoId: "cp9", placed: expect.objectContaining({ mediaId: "m9", sessionPostId: "sp1" }) }));
  });

  it("an X deck's tiles are 16:9 and its chip names the shape", () => {
    mount(transformActionCards([slide(1, { aspect: "16:9" }), slide(2, { aspect: "16:9" })])!);
    expect(screen.getAllByTestId("carousel-strip-slide")[0].className).toContain("aspect-video");
    expect(drawingAspect("draw_slides_4_16x9")).toBe("16:9");
    expect(getToolInfo("draw_slides_4_16x9", {}).label).toMatchObject({ values: { count: "4" } });
  });

  it("the chip counts the slides and draws its dots at 4:5", () => {
    const info = getToolInfo("draw_slides_5", {});
    expect(info.image).toBe(true);
    expect(info.label).toMatchObject({ id: "chat.tool.draw_slides.running", values: { count: "5" } });
    expect(drawingAspect("draw_slides_5")).toBe("4:5");
    expect(drawingAspect("draw_image")).toBeNull();
  });
});
