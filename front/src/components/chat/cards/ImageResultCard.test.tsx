/** An image turn's result card: read from the payload's `kind: "image"` card — the image
 * (its viewer), its chat number, where it is (a post, or why it stayed in the chat, by `reason_code`), what it
 * cost, Edit and Regenerate; a failed one says why and offers Try again; Regenerate is a new press each time. */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { transformActionCards, type BackendActionCard } from "@/services/actionCards";
import type { ActionCard, SessionPost } from "@/types/session";
import { ChatPostsProvider } from "@/components/chat/attachments/ChatPostsContext";
import { TooltipProvider } from "@/components/ui/tooltip";

const replaceWithChatPhoto = vi.fn();
vi.mock("@/services/chatPhotoAttach", () => ({
  attachChatPhotoToPost: vi.fn(),
  replaceWithChatPhoto: (...args: unknown[]) => replaceWithChatPhoto(...args),
}));
const gate = { creditBalance: 200 as number | "unlimited" | null };
vi.mock("@/contexts/CalendarGateContext", () => ({ useOptionalCalendarGate: () => gate }));
const openBuyCredits = vi.fn();
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits })));
// The image models' display names: the chip and the viewer name the model by its label.
const imageModels = {
  aspects: ["1:1", "4:5", "16:9"], default_model: "google/gemini-nano-banana-3", match_aspects: [], prompt_max: 4000,
  models: [{ id: "google/gemini-nano-banana-3", label: "Nano Banana 2", default_resolution: "1K" }],
};
vi.mock("@/components/media/useAiImageModels", () => ({ useAiImageModels: () => imageModels }));
// Add as element (a sheet's Save as character opens it): what it was started with.
const addAsElementStart = vi.fn(async () => {});
vi.mock("@/components/elements/useAddAsElement", () => ({
  useAddAsElement: () => ({ start: addAsElementStart, busy: false, dialog: null }),
}));

import { StudioActionCards } from "./StudioActionCards";
import type { ImageCardActions } from "./ImageResultCard";
import { hasDrawingImage, imageCardPhoto, imageCardPlannedTarget, imageCardRegenerateTurn, imageCardRetryTurn, placedOnOf } from "./imageCardTurns";

function backendCard(over: Partial<BackendActionCard> = {}): BackendActionCard {
  return {
    kind: "image",
    generation: {
      id: "g1", status: "succeeded", error_code: null, credits_charged: 14, image_url: "https://cdn.test/cp7.png",
    },
    chat_photo_id: "cp7", photo_n: 3, prompt: "A cup of coffee", model: "google/gemini-nano-banana-3", aspect: "match",
    references: [{ kind: "chat_photo", id: "cp1", n: 1, url: "https://cdn.test/cp1.jpg" }],
    price_credits: 14,
    placed: { session_post_id: "sp2", number: 2, media_id: "m9" },
    ...over,
  } as BackendActionCard;
}

const imageCard = (over: Partial<BackendActionCard> = {}): ActionCard => transformActionCards([backendCard(over)])![0];

function mount(card: ActionCard, { postCount = 2, latest = true, readOnly = false } = {}) {
  const actions: ImageCardActions = {
    edit: vi.fn(), regenerate: vi.fn(), retry: vi.fn(), writePost: vi.fn(), deletePhoto: vi.fn(async () => {}),
  };
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <StudioActionCards
        cards={[card]} accounts={[]} latest={latest} cancelled={new Set()} scheduledAt={new Map()}
        onOpenReceipt={vi.fn()} onOpenPlan={vi.fn()} onCancel={vi.fn()} onScheduleAt={vi.fn()}
        imageActions={readOnly ? undefined : actions} postCount={postCount}
      />
    </IntlProvider>,
  );
  return actions;
}

async function openMore() {
  fireEvent.keyDown(screen.getByTestId("image-result-more"), { key: "ArrowDown" });
  await screen.findByRole("menu");
}

beforeEach(() => {
  gate.creditBalance = 200;
  openBuyCredits.mockReset();
});

describe("image result card", () => {
  it("reads the backend card", () => {
    expect(imageCard()).toMatchObject({
      kind: "image", chatPhotoId: "cp7", photoN: 3, aspect: "match", priceCredits: 14,
      references: [{ kind: "chat_photo", id: "cp1", n: 1, url: "https://cdn.test/cp1.jpg" }],
      placed: { sessionPostId: "sp2", number: 2, mediaId: "m9", replacedMediaId: null }, reasonCode: null,
      generation: { status: "succeeded", creditsCharged: 14, imageUrl: "https://cdn.test/cp7.png" },
    });
  });

  it("Regenerate with another model: the other models with their price; a pick fills the turn on that model", async () => {
    const seedream = {
      id: "bytedance-seed/seedream-5-5", label: "Seedream 5.5", default_resolution: "2K", price_credits: 7, price_credits_with_photos: 7,
      resolutions: [{ id: "2K", price_credits: 7, price_credits_with_photos: 7 }],
    };
    imageModels.models.push(seedream as never);
    try {
      const card = imageCard();
      const actions = mount(card);
      await openMore();
      fireEvent.pointerMove(screen.getByTestId("image-result-regenerate-other"));
      fireEvent.keyDown(screen.getByTestId("image-result-regenerate-other"), { key: "ArrowRight" });
      const items = await screen.findAllByTestId("image-result-regenerate-model");
      expect(items.map((item) => item.getAttribute("data-model"))).toEqual(["bytedance-seed/seedream-5-5"]);
      fireEvent.click(items[0]);
      expect(actions.regenerate).toHaveBeenCalledWith(card, seedream);
      // The turn: same words and photos on Seedream, at its own tier (the card's 1K is not one of its tiers).
      const turn = imageCardRegenerateTurn({ ...card, resolution: "1K" }, seedream);
      expect(turn).toMatchObject({ model: "bytedance-seed/seedream-5-5", resolution: "2K", prompt: "A cup of coffee" });
      expect(imageCardRegenerateTurn({ ...card, resolution: "1K" })).toMatchObject({ model: "google/gemini-nano-banana-3", resolution: "1K" });
    } finally {
      imageModels.models.pop();
    }
  });

  it("shows the image on its post, its number on it and no cost line; Edit and menu Regenerate start from it", async () => {
    const card = imageCard();
    const actions = mount(card);
    expect(screen.getByTestId("image-result-image")).toHaveAttribute("src", "https://cdn.test/cp7.png");
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("On post 2");
    expect(screen.queryByTestId("image-result-charged")).toBeNull();
    expect(screen.getByTestId("image-result-number")).toHaveTextContent("3");
    expect(screen.queryByTestId("image-result-download")).toBeNull();
    expect(screen.queryByTestId("chat-photo-add-to-post")).toBeNull();
    fireEvent.click(screen.getByTestId("image-result-edit"));
    expect(actions.edit).toHaveBeenCalledWith(card);
    await openMore();
    expect(screen.getByRole("menuitem", { name: "Download" })).toBeInTheDocument();
    // Regenerate keeps the same request and fills the composer.
    expect(screen.getByTestId("image-result-regenerate")).toHaveTextContent(/^Regenerate with Nano Banana 2…$/);
    fireEvent.click(screen.getByTestId("image-result-regenerate"));
    expect(actions.regenerate).toHaveBeenCalledWith(card);
    // The image opens the chat photo viewer; a generated image is in the library already: no Save to library.
    fireEvent.click(screen.getByRole("button", { name: "Open Photo 3" }));
    expect(screen.getByTestId("chat-photo-dialog")).toBeInTheDocument();
    expect(screen.queryByTestId("chat-photo-save-library")).toBeNull();
  });

  it.each([
    [1, "On post 2 (first part)"],
    [3, "On post 2 (part 3)"],
  ] as const)("on a thread names the part it is on (part %s)", (part, text) => {
    const card = imageCard({ placed: { session_post_id: "sp2", number: 2, media_id: "m9", part } } as Partial<BackendActionCard>);
    expect(card.placed?.part).toBe(part);
    mount(card);
    expect(screen.getByTestId("image-result-where")).toHaveTextContent(text);
  });

  it.each([
    ["post_full", "Not attached — the post has no room for more media"],
    ["media_mix", "Not attached — the post has a video or GIF that must go alone"],
    ["post_unavailable", "Not attached — the post couldn't take it right now"],
    ["post_gone", "Not attached — the post was deleted or archived"],
  ])("says why it stayed in the chat (%s)", (reason, text) => {
    mount(imageCard({ placed: null, reason_code: reason as BackendActionCard["reason_code"] }));
    expect(screen.getByTestId("image-result-where")).toHaveTextContent(`${text}`);
  });

  it("left in the chat by choice says nothing: its Add to post icon does", () => {
    mount(imageCard({ placed: null, reason_code: "no_target" }));
    expect(screen.queryByTestId("image-result-where")).toBeNull();
  });

  it("says where the image is now: replaced on its post by a newer version, put on a post later, or taken off", () => {
    const replaced = imageCard({ placed: null, replaced_on: { session_post_id: "sp2", number: 2 } } as Partial<BackendActionCard>);
    expect(replaced.replacedOn).toEqual({ sessionPostId: "sp2", number: 2 });
    mount(replaced);
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("Replaced on post 2 by a newer version");
    expect(screen.getByTestId("image-result-where")).not.toHaveTextContent("On post 2");
  });

  it("drawn for the chat, then put on a post (the agent, Add to post): on that post, not 'In the chat'", () => {
    mount(imageCard({ placed: { session_post_id: "sp1", number: 1, media_id: "m3" }, reason_code: "no_target" }));
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("On post 1");
    expect(screen.getByTestId("image-result-where")).not.toHaveTextContent("In the chat");
  });

  it("put on a post by its turn and taken off since: no longer on a post", () => {
    mount(imageCard({ placed: null, reason_code: null }));
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("No longer on a post");
  });

  it("replaced where the post left the board: no post number", () => {
    mount(imageCard({ placed: null, replaced_on: { session_post_id: "sp9", number: null } } as Partial<BackendActionCard>));
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("Replaced by a newer version");
  });

  // The line read "the post was deleted or archived" and offered Add to post 1 for a post on X.
  it("not attached and the one post went out: says so and offers a new draft", () => {
    const sent: SessionPost = {
      id: "sp1", post: "One", parts: null, isThread: false, createdAt: "", updatedAt: "", archivedAt: null, parentId: null,
      model: null, dbPostId: null, topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
      socialConnectionId: null, contentPlatform: "x",
      placement: { state: "published", at: null, connectionIds: [], postId: null, deleted: true },
    };
    render(
      <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
        <ChatPostsProvider enabled sessionId="s1" posts={[sent]} messages={[]} busy={false} onAttached={vi.fn()}>
          <StudioActionCards
            cards={[imageCard({ placed: null, reason_code: "post_gone" })]} accounts={[]} latest cancelled={new Set()}
            scheduledAt={new Map()} onOpenReceipt={vi.fn()} onOpenPlan={vi.fn()} onCancel={vi.fn()} onScheduleAt={vi.fn()}
            imageActions={{ edit: vi.fn(), regenerate: vi.fn(), retry: vi.fn(), writePost: vi.fn() }} postCount={1}
          />
        </ChatPostsProvider>
      </IntlProvider>,
    );
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("Not attached — post 1 was deleted from X");
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveAccessibleName("New draft with this image"); // an icon on the media, its words its name
  });

  it("with no posts offers to write one for the image", () => {
    const card = imageCard({ placed: null, reason_code: "no_target" });
    const actions = mount(card, { postCount: 0 });
    expect(screen.queryByTestId("image-result-where")).toBeNull(); // Write a post says it
    fireEvent.click(screen.getByTestId("image-result-write-post"));
    expect(actions.writePost).toHaveBeenCalledWith(card);
  });

  it("a Create character sheet's Save as character opens Add as element on its category; any other image has none", () => {
    const card = imageCard({ save_as: "character" });
    expect(card.saveAs).toBe("character");
    mount(card);
    fireEvent.click(screen.getByTestId("image-result-save-character"));
    expect(addAsElementStart).toHaveBeenCalledWith({ chatPhotoId: imageCardPhoto(card)!.id, category: "character" });
    cleanup();
    addAsElementStart.mockClear();
    const place = imageCard({ save_as: "location" });
    mount(place);
    expect(screen.getByTestId("image-result-save-character")).toHaveTextContent("Save as location");
    fireEvent.click(screen.getByTestId("image-result-save-character"));
    expect(addAsElementStart).toHaveBeenCalledWith({ chatPhotoId: imageCardPhoto(place)!.id, category: "location" });
    cleanup();
    mount(imageCard());
    expect(screen.queryByTestId("image-result-save-character")).toBeNull();
    cleanup();
    mount(imageCard({ save_as: "character" }), { latest: false }); // answered or passed: the question is gone
    expect(screen.queryByTestId("image-result-save-character")).toBeNull();
    cleanup();
    // Already a file of an element: nothing to save; its menu edits that element.
    mount(imageCard({ save_as: "character", element: { id: "e1", slug: "mia", name: "Mia" } }));
    expect(screen.queryByTestId("image-result-save-character")).toBeNull();
  });

  it("a failed one offers Try again, no second error line — the reply above says why", () => {
    const card = imageCard({
      generation: { id: "g1", status: "failed", error_code: "refused_by_provider", credits_charged: 0, image_url: null },
      chat_photo_id: null, photo_n: null, placed: null,
    } as Partial<BackendActionCard>);
    const actions = mount(card);
    expect(screen.getByTestId("action-image-result")).not.toHaveTextContent(/wouldn't draw|went wrong|charged/);
    expect(screen.queryByTestId("image-result-edit")).toBeNull();
    fireEvent.click(screen.getByTestId("image-result-retry"));
    expect(actions.retry).toHaveBeenCalledWith(card);
  });

  it("a failure of our provider account offers no Try again — it would fail the same", () => {
    mount(imageCard({
      generation: { id: "g1", status: "failed", error_code: "provider_unavailable", credits_charged: 0, image_url: null },
      chat_photo_id: null, photo_n: null, placed: null,
    } as Partial<BackendActionCard>));
    expect(screen.queryByTestId("image-result-retry")).toBeNull();
  });

  it("while it runs shows the drawing line", () => {
    mount(imageCard({ generation: { id: "g1", status: "running", error_code: null, credits_charged: 0, image_url: null } } as Partial<BackendActionCard>));
    expect(screen.getByTestId("action-image-result")).toHaveTextContent("Drawing the image...");
    // The gradient in the image's shape, where the image will be.
    expect(screen.getByTestId("image-drawing")).toHaveStyle({ aspectRatio: "1" });
  });

  it("while it runs the gradient takes the card's shape", () => {
    mount(imageCard({ aspect: "4:5", generation: { id: "g1", status: "queued", error_code: null, credits_charged: 0, image_url: null } } as Partial<BackendActionCard>));
    expect(screen.getByTestId("action-image-result")).toHaveAttribute("data-status", "running");
    expect(screen.getByTestId("image-drawing")).toHaveStyle({ aspectRatio: "0.8" });
  });

  it("stopped while it drew: says it is still drawing and will appear here", () => {
    mount(imageCard({
      generation: { id: "g1", status: "running", error_code: null, credits_charged: 0, image_url: null },
      placed: null, reason_code: "stopped",
    } as Partial<BackendActionCard>));
    expect(screen.getByTestId("action-image-result")).toHaveTextContent("Still drawing — it will appear here");
  });

  it("stopped, then drawn: the image as any other, no number until the next turn gives one, no warning", () => {
    mount(imageCard({ placed: null, reason_code: "stopped", photo_n: null }));
    expect(screen.getByTestId("image-result-image")).toHaveAttribute("src", "https://cdn.test/cp7.png");
    expect(screen.queryByTestId("image-result-where")).toBeNull();
    expect(screen.getByTestId("action-image-result")).not.toHaveTextContent(/Photo \d|Still drawing|Not attached/);
    expect(screen.getByTestId("image-result-edit")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open Photo" }));
    expect(screen.getByTestId("chat-photo-dialog")).toBeInTheDocument();
  });

  it("stopped before it started: only Try again (the reply says it was stopped)", () => {
    mount(imageCard({
      generation: { id: "g1", status: "failed", error_code: "cancelled", credits_charged: 0, image_url: null },
      chat_photo_id: null, photo_n: null, placed: null,
    } as Partial<BackendActionCard>));
    expect(screen.getByTestId("action-image-result")).not.toHaveTextContent(/Stopped/);
    expect(screen.getByTestId("image-result-retry")).toBeInTheDocument();
  });


  it.each([false, true])("free image actions work at a negative balance (refused=%s)", async (refused) => {
    gate.creditBalance = -5;
    const card = imageCard({ price_credits: 0, ...(refused ? { generation: null, reason_code: "credit_limit" } : {}) });
    const actions = mount(card);
    if (!refused) await openMore();
    const button = screen.getByTestId(refused ? "image-result-retry" : "image-result-regenerate");
    expect(button).not.toHaveAttribute("data-disabled");
    fireEvent.click(button);
    expect(refused ? actions.retry : actions.regenerate).toHaveBeenCalledWith(card);
    expect(screen.queryByTestId("image-result-buy-credits")).toBeNull();
  });

  it("short of credits: Regenerate waits and Buy credits asks for the difference", async () => {
    gate.creditBalance = 10;
    mount(imageCard());
    await openMore();
    expect(screen.getByTestId("image-result-regenerate")).toHaveAttribute("data-disabled");
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    fireEvent.click(screen.getByTestId("image-result-buy-credits"));
    expect(openBuyCredits).toHaveBeenCalledWith({ neededCredits: 4 });
  });

  describe("an image its turn could not start: no generation, the refusal as its reason_code", () => {
    const refused = (code: string, over: Partial<BackendActionCard> = {}) => imageCard({
      generation: null, chat_photo_id: null, photo_n: null, placed: null, reason_code: code,
      target: { kind: "post", session_post_id: "sp2" }, replace_media_id: "m4", ...over,
    } as Partial<BackendActionCard>);





    it("credits bought since: Try again, no Buy credits", () => {
      gate.creditBalance = 200;
      const card = refused("credit_limit");
      const actions = mount(card);
      expect(screen.queryByTestId("image-result-buy-credits")).toBeNull();
      fireEvent.click(screen.getByTestId("image-result-retry"));
      expect(actions.retry).toHaveBeenCalledWith(card);
    });

    it("the hour's limit: try again later, no button that would be refused again", () => {
      mount(refused("rate_limited"));
      expect(screen.getByTestId("image-result-refused")).toHaveTextContent("as many images as one hour allows. Try again later.");
      expect(screen.queryByTestId("image-result-retry")).toBeNull();
      cleanup();
      const card = refused("rate_limited", { retry_at: "2026-11-22T18:45:00Z" } as Partial<BackendActionCard>);
      expect(card.retryAt).toBe("2026-11-22T18:45:00Z");
      mount(card);
      expect(screen.getByTestId("image-result-refused")).toHaveTextContent(/Try again after \d{1,2}:45/);
    });

    it("a photo gone: names the photo it was to start from", () => {
      mount(refused("reference_unavailable"));
      expect(screen.getByTestId("image-result-refused")).toHaveTextContent("Not drawn — Photo 1 can't be used any more (deleted or expired).");
      expect(screen.queryByTestId("image-result-retry")).toBeNull();
    });

    it("another refusal: Try again, at its price", () => {
      const card = refused("not_started");
      const actions = mount(card);
      expect(screen.getByTestId("image-result-refused")).toHaveTextContent("Not drawn — the image couldn't be started.");
      fireEvent.click(screen.getByTestId("image-result-retry"));
      expect(actions.retry).toHaveBeenCalledWith(card);
    });

    it("its Try again goes where it was to go, in place of the image it was to replace, while that post is on the board", () => {
      const card = refused("not_started");
      expect(card.target).toEqual({ kind: "post", sessionPostId: "sp2" });
      expect(imageCardPlannedTarget(card, ["sp1", "sp2"])).toEqual({ kind: "post", postId: "sp2" });
      expect(imageCardPlannedTarget(card, ["sp1"])).toBeNull();
      expect(imageCardPlannedTarget(imageCard(), ["sp2"])).toBeNull();
      expect(imageCardRetryTurn(card, { kind: "post", postId: "sp2" })).toMatchObject({ target: { kind: "post", postId: "sp2" }, replaceMediaId: "m4" });
      expect(imageCardRetryTurn(card, { kind: "post", postId: "sp1" })).not.toHaveProperty("replaceMediaId");
    });
  });


  it("its viewer shows the exact prompt sent, the model, shape, resolution and base photos beside it", () => {
    mount(imageCard({ sent_prompt: "A cup of coffee on a wooden table, morning light", verbatim: false, aspect: "4:5", resolution: "2K" } as Partial<BackendActionCard>));
    fireEvent.click(screen.getByRole("button", { name: "Open Photo 3" }));
    expect(screen.getByTestId("generated-image-prompt")).toHaveTextContent("A cup of coffee on a wooden table, morning light");
    expect(screen.queryByTestId("generated-image-verbatim")).toBeNull();
    expect(screen.getByTestId("generated-image-model")).toHaveTextContent("Nano Banana 2");
    expect(screen.getByTestId("generated-image-aspect")).toHaveTextContent("Portrait 4:5");
    expect(screen.getByTestId("generated-image-resolution")).toHaveTextContent("2K");
    expect(screen.getByTestId("generated-image-photos")).toHaveTextContent("Photo 1");
    expect(screen.getByTestId("generated-image-prompt-copy")).toBeInTheDocument();
  });

  it("its viewer: the user's own prompt says it went as written; an older card shows its prompt", () => {
    mount(imageCard({ sent_prompt: "neon cat, 35mm", verbatim: true } as Partial<BackendActionCard>));
    fireEvent.click(screen.getByRole("button", { name: "Open Photo 3" }));
    expect(screen.getByTestId("generated-image-prompt")).toHaveTextContent("neon cat, 35mm");
    expect(screen.getByTestId("generated-image-verbatim")).toHaveTextContent("Your own prompt, sent as written");
    cleanup();
    mount(imageCard({ references: [] }));
    fireEvent.click(screen.getByRole("button", { name: "Open Photo 3" }));
    expect(screen.getByTestId("generated-image-prompt")).toHaveTextContent("A cup of coffee");
    expect(screen.queryByTestId("generated-image-photos")).toBeNull();
  });

  it("its viewer names a style example apart from the photos it started from", () => {
    mount(imageCard({ references: [
      { kind: "chat_photo", id: "cp1", n: 1 },
      { kind: "chat_photo", id: "cp2", n: 2, role: "example" },
    ] } as Partial<BackendActionCard>));
    fireEvent.click(screen.getByRole("button", { name: "Open Photo 3" }));
    expect(screen.getByTestId("generated-image-photos")).toHaveTextContent(/^Started fromPhoto 1$/);
    expect(screen.getByTestId("generated-image-examples")).toHaveTextContent("Style examplePhoto 2");
  });

  it.each(["click", "keyboard"])("Details returns focus to More after %s selection, and artwork returns to itself", async (selection) => {
    mount(imageCard());
    const more = screen.getByTestId("image-result-more");
    more.focus();
    fireEvent.keyDown(more, { key: "Enter" });
    const details = await screen.findByTestId("image-result-info");
    details.focus();
    if (selection === "click") fireEvent.click(details);
    else fireEvent.keyDown(details, { key: "Enter" });
    const dialog = await screen.findByTestId("chat-photo-dialog");
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(document.activeElement).toBe(more));
    const artwork = screen.getByRole("button", { name: "Open Photo 3" });
    artwork.focus();
    fireEvent.click(artwork);
    fireEvent.keyDown(await screen.findByTestId("chat-photo-dialog"), { key: "Escape" });
    await waitFor(() => expect(document.activeElement).toBe(artwork));
  });

  it("deletes the chat source through the menu without starting a model turn", async () => {
    const actions = mount(imageCard());
    await openMore();
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete from chat" }));
    await waitFor(() => expect(actions.deletePhoto).toHaveBeenCalledWith(expect.objectContaining({ id: "cp7" })));
    expect(actions.regenerate).not.toHaveBeenCalled();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByTestId("action-image-result")));
  });

  it("read-only keeps viewing and download, without mutation actions", async () => {
    mount(imageCard(), { readOnly: true });
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("On post 2");
    await openMore();
    expect(screen.queryByTestId("image-result-edit")).toBeNull();
    expect(screen.queryByTestId("image-result-regenerate")).toBeNull();
    expect(screen.getByTestId("image-result-download")).toBeInTheDocument();
  });
});

// Another version stands on posts.
describe("versions of an image", () => {
  const on = (...numbers: number[]) => numbers.map((n) => ({ session_post_id: `sp${n}`, number: n, media_id: `m${n}` }));
  const version = (over: Partial<BackendActionCard> = {}) =>
    imageCard({ placed: null, reason_code: "no_target", version_of: "cp1", versions: ["cp1", "cp7"], replaces_on: on(1, 2, 3), ...over } as Partial<BackendActionCard>);

  function mountInChat(card: ActionCard, { posts = 3, busy = false } = {}) {
    const board = Array.from({ length: posts }, (_, i) => ({ id: `sp${i + 1}`, post: `Words ${i + 1}` }) as SessionPost);
    const actions: ImageCardActions = { edit: vi.fn(), regenerate: vi.fn(), retry: vi.fn(), writePost: vi.fn() };
    render(
      <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
        <TooltipProvider>
          <ChatPostsProvider enabled sessionId="s1" posts={board} messages={[]} busy={busy} onAttached={vi.fn()} onReplaced={onReplaced}>
            <StudioActionCards
              cards={[card]} accounts={[]} latest cancelled={new Set()} scheduledAt={new Map()}
              onOpenReceipt={vi.fn()} onOpenPlan={vi.fn()} onCancel={vi.fn()} onScheduleAt={vi.fn()}
              imageActions={actions} postCount={posts}
            />
          </ChatPostsProvider>
        </TooltipProvider>
      </IntlProvider>,
    );
  }
  const onReplaced = vi.fn();
  beforeEach(() => { onReplaced.mockReset(); replaceWithChatPhoto.mockReset(); });

  it("names every post it is on", () => {
    mount(imageCard({ placed_on: on(1, 2, 3) } as Partial<BackendActionCard>));
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("On posts 1, 2, 3");
  });

  it("in the chat while posts have another version: says so, and Replace puts it on all of them", async () => {
    const answer = { photo_n: 3, posts: [1, 2, 3].map((n) => ({ post_id: `sp${n}`, number: n, replaced: 1, code: null, media: [] })) };
    replaceWithChatPhoto.mockResolvedValue(answer);
    mountInChat(version());
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("In the chat — posts 1, 2, 3 have another version");
    const button = screen.getByTestId("image-result-replace");
    expect(button).toHaveAccessibleName("Replace on posts 1, 2, 3");
    fireEvent.click(button);
    expect(button).toBeDisabled();
    expect(replaceWithChatPhoto).toHaveBeenCalledWith("cp7", "s1", undefined);
    await waitFor(() => expect(onReplaced).toHaveBeenCalledWith(answer));
    await waitFor(() => expect(button).toBeEnabled());
    expect(screen.getByTestId("chat-photo-add-to-post")).toBeInTheDocument();
  });

  it("one post: one button; more than four: how many", () => {
    mountInChat(version({ replaces_on: on(1) } as Partial<BackendActionCard>), { posts: 1 });
    expect(screen.getByTestId("image-result-replace")).toHaveAccessibleName("Replace on post 1");
    expect(screen.queryByTestId("chat-photo-add-to-post")).toBeNull();
    cleanup();
    mountInChat(version({ replaces_on: on(1, 2, 3, 4, 5, 6) } as Partial<BackendActionCard>), { posts: 6 });
    expect(screen.getByTestId("image-result-replace")).toHaveAccessibleName("Replace on 6 posts");
  });

  it("waits for a running turn; none outside the owner's chat; the Replaced line stays where it applies", () => {
    mountInChat(version(), { busy: true });
    expect(screen.getByTestId("image-result-replace")).toBeDisabled();
    cleanup();
    mount(version());
    expect(screen.queryByTestId("image-result-replace")).toBeNull();
    cleanup();
    mount(version({ replaced_on: { session_post_id: "sp2", number: 2 } } as Partial<BackendActionCard>));
    expect(screen.getByTestId("image-result-where")).toHaveTextContent("Replaced on post 2 by a newer version");
  });
});

describe("what the card starts next", () => {
  it("Edit: this image is the composer's photo; every place it is on (an older answer: the first)", () => {
    expect(imageCardPhoto(imageCard())).toEqual({ id: "cp7", n: 3, url: "https://cdn.test/cp7.png" });
    expect(placedOnOf(imageCard()).map((p) => p.sessionPostId)).toEqual(["sp2"]);
    expect(placedOnOf(imageCard({ placed: null }))).toEqual([]);
  });

  it("Try again: the same prompt, model, shape and photos, a new key, where the chat's rule puts it now", () => {
    const first = imageCardRetryTurn(imageCard(), { kind: "post", postId: "sp1" })!;
    expect(first).toMatchObject({
      prompt: "A cup of coffee", model: "google/gemini-nano-banana-3", aspect: "match",
      references: [{ kind: "chat_photo", id: "cp1" }], target: { kind: "post", postId: "sp1" },
      source: "result_try_again",
    });
    expect(imageCardRetryTurn(imageCard(), { kind: "chat" })!.idempotencyKey).not.toBe(first.idempotencyKey);
  });

  it("Regenerate: the same request with a new key each press, a new version in the chat", () => {
    const card = imageCard();
    const first = imageCardRegenerateTurn(card)!;
    const second = imageCardRegenerateTurn(card)!;
    expect(first).toMatchObject({
      prompt: "A cup of coffee", model: "google/gemini-nano-banana-3", aspect: "match",
      references: [{ kind: "chat_photo", id: "cp1" }], target: { kind: "chat" }, versionOf: "cp7",
      source: "result_regenerate",
    });
    expect(first).not.toHaveProperty("replaceMediaId");
    // A carousel's slide goes back to its own post and place; a failed version's Try again is still a version.
    expect(imageCardRegenerateTurn(imageCard({ carousel_id: "deck", slide: 2 } as Partial<BackendActionCard>))!).toMatchObject({
      target: { kind: "post", postId: "sp2" }, replaceMediaId: "m9", versionOf: "cp7",
    });
    expect(imageCardRetryTurn(imageCard({ version_of: "cp1" } as Partial<BackendActionCard>), { kind: "chat" })!.versionOf).toBe("cp1");
    expect(first.idempotencyKey).not.toBe(second.idempotencyKey);
  });

  it("Regenerate and Try again ask at the card's resolution; an older card names none (its model's default)", () => {
    expect(imageCardRegenerateTurn(imageCard({ resolution: "4K" }))!.resolution).toBe("4K");
    expect(imageCardRetryTurn(imageCard({ resolution: "2K" }), { kind: "chat" })!.resolution).toBe("2K");
    expect(imageCardRegenerateTurn(imageCard())).not.toHaveProperty("resolution");
  });

  it("asks for a shape the server takes: a ratio \"Like the photo\" resolved to is \"match\" again", () => {
    expect(imageCardRegenerateTurn(imageCard({ aspect: "4:3" }))!.aspect).toBe("match");
    expect(imageCardRegenerateTurn(imageCard({ aspect: "4:5" }))!.aspect).toBe("4:5");
    expect(imageCardRegenerateTurn(imageCard({ aspect: "4:3", references: [] }))!.aspect).toBe("1:1");
    expect(imageCardRetryTurn(imageCard({ aspect: "3:2" }), { kind: "chat" })!.aspect).toBe("match");
  });

  it("a post image this one took the place of is gone: this image, its chat photo, is the base again", () => {
    const card = imageCard({
      references: [
        { kind: "post_media", id: "m4", url: "https://cdn.test/m4.jpg" },
        { kind: "chat_photo", id: "cp1", n: 1, url: "https://cdn.test/cp1.jpg" },
      ],
      placed: { session_post_id: "sp2", number: 2, media_id: "m9", replaced_media_id: "m4" },
    });
    expect(imageCardRegenerateTurn(card)!).toMatchObject({
      references: [{ kind: "chat_photo", id: "cp7" }, { kind: "chat_photo", id: "cp1" }], versionOf: "cp7",
    });
  });
});

describe("a card still drawing", () => {
  const offer = (status: "queued" | "running" | "succeeded" | "failed" | null) => transformActionCards([{
    kind: "image_offer", offer_id: "o1", prompt: "a cup", model: "google/gemini-nano-banana-3", price_credits: 14,
    ...(status ? { generation: { id: "g2", status, error_code: null, credits_charged: 0, image_url: null } } : {}),
  } as BackendActionCard])![0];
  const drawn = (status: "queued" | "running" | "succeeded" | "failed") =>
    imageCard({ generation: { id: "g1", status, error_code: null, credits_charged: 0, image_url: null } });

  it("is an image turn's card or an offer's click queued or running; the chat re-reads while one is there", () => {
    expect(hasDrawingImage([{ cards: [drawn("running")] }])).toBe(true);
    expect(hasDrawingImage([{ cards: [drawn("queued")] }])).toBe(true);
    expect(hasDrawingImage([{ cards: [offer("running")] }])).toBe(true);
  });

  it("is none once made or failed, an offer not clicked, or no cards", () => {
    expect(hasDrawingImage([{ cards: [drawn("succeeded"), drawn("failed"), offer(null), offer("succeeded")] }])).toBe(false);
    expect(hasDrawingImage([{ cards: undefined }, {}])).toBe(false);
    expect(hasDrawingImage(undefined)).toBe(false);
  });
});
