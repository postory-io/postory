/**
 * The Studio chat's image settings on the real page (S5b ):
 * no image mode — every message is a normal one that carries the composer's image settings as its
 * image_defaults (model, shape and, when picked, where); the server draws only when the words ask. A result's
 * Edit puts its image in the composer ("What should change?") and the message goes with it as a photo; a post
 * card's Generate image puts "Create an image for post N" there; a first message handed over from /app goes out
 * once with the settings it was sent with. Only HTTP is faked.
 */
import { http, HttpResponse } from "msw";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";

import { resetAiImageModelsCache } from "@/components/media/useAiImageModels";

import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, wire, wirePost, wireSession, wireTask, type WireSession } from "./chatTestKit";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.setConfig({ testTimeout: 30_000 });

const MODELS = {
  models: [{
    id: "google/gemini-nano-banana-3", label: "Nano Banana 3", price_credits: 14, price_credits_with_photos: 14,
    max_references: 3, match_aspects: ["1:1"],
  }],
  default_model: "google/gemini-nano-banana-3", aspects: ["1:1", "4:5", "16:9"], match_aspects: ["1:1"], prompt_max: 2000,
};

const POSTS = [wirePost("sp1", { post: "Morning coffee rituals" }), wirePost("sp2", { post: "Our new office" })];

/** The reply's image card, as the backend writes it for a turn placed on `sp2`. */
function imageReply() {
  return {
    ...wire.agent("Here is your image."),
    cards: [{
      kind: "image",
      generation: { id: "g1", status: "succeeded", error_code: null, credits_charged: 14, image_url: "https://cdn.test/cp1.png" },
      chat_photo_id: "cp1", photo_n: 1, prompt: "A cup of coffee", model: "google/gemini-nano-banana-3", aspect: "1:1",
      references: [], price_credits: 14, placed: { session_post_id: "sp2", number: 2, media_id: "m1" },
    }],
  };
}

/** The server side of one turn: the send's body, then a transcript with the message and its image card. */
function serveImageTurn(session: Partial<WireSession>) {
  const sent: Record<string, unknown>[] = [];
  let reads = 0;
  const transcript = () => {
    const body = sent[0];
    if (!body) return wireSession(session);
    const bubble = { ...wire.user(String(body.message ?? "")), client_turn_id: body.client_turn_id };
    return wireSession({ ...session, messages: [...(session.messages ?? []), bubble, imageReply()] as WireSession["messages"] });
  };
  server.use(
    http.get(api("/api/images/models"), () => HttpResponse.json(MODELS)),
    http.get(api(`/api/sessions/${SESSION_ID}`), () => { reads++; return HttpResponse.json(transcript()); }),
    http.get(api(`/api/sessions/${SESSION_ID}/task`), () => HttpResponse.json(sent.length && reads < 3 ? wireTask("processing") : wireTask("completed"))),
    http.post(api(`/api/sessions/${SESSION_ID}/messages`), async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ task_id: "t1", session: wireSession(session) });
    }),
  );
  return sent;
}

beforeEach(() => {
  setRouteParams({ id: SESSION_ID });
  localStorage.clear();
  resetAiImageModelsCache();
});


/** Regenerate… lives in the image's ⋯ menu: open it, then pick it. */
async function regenerate(user: { click: (el: Element) => Promise<void> }, card: HTMLElement) {
  await user.click(within(card).getByTestId("image-result-more"));
  await user.click(await screen.findByTestId("image-result-regenerate"));
}

describe("image settings in the Studio chat", () => {
  it("a message asking for a post and an image is one normal message with the settings; the image card says where", async () => {
    const user = userEvent.setup();
    const sent = serveImageTurn({ posts: POSTS, selected_post_id: "sp2", messages: [wire.user("two posts"), wire.agent("answer")] });
    renderChatPage(<PostDetailPage />);
    await screen.findByText("answer");

    await user.click(screen.getByTestId("chat-image-mode"));
    const panel = await screen.findByTestId("chat-image-popover");
    await within(panel).findByTestId("ai-image-model");
    // Auto: what the chat's rule picks now is said under it.
    expect(within(panel).getByRole("radio", { name: "Auto, Post 2" })).toBeChecked();
    await user.click(within(panel).getByRole("radio", { name: "Wide 16:9" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("chat-image-chip")).toBeNull();
    await user.type(screen.getByTestId("chat-composer"), "Write a post about coffee and create an image for it{Enter}");

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({
      message: "Write a post about coffee and create an image for it",
      client_turn_id: expect.any(String),
      image_defaults: { model: "google/gemini-nano-banana-3", aspect: "16:9" },
    });
    // Auto: the server's rule picks the place; no image turn, no intent from the page.
    expect(sent[0].image).toBeUndefined();
    expect(sent[0].intent).toBeUndefined();
    expect((sent[0].image_defaults as Record<string, unknown>).target).toBeUndefined();

    const card = await screen.findByTestId("action-image-result");
    expect(within(card).getByTestId("image-result-where")).toHaveTextContent("On post 2");
    expect(within(card).queryByTestId("image-result-charged")).toBeNull(); // the cost is in its details
  });

  it("Where: a post or the chat alone goes as the settings' target", async () => {
    const user = userEvent.setup();
    const sent = serveImageTurn({ posts: POSTS, selected_post_id: "sp2", messages: [wire.agent("answer")] });
    renderChatPage(<PostDetailPage />);
    await screen.findByText("answer");
    await user.click(screen.getByTestId("chat-image-mode"));
    const panel = await screen.findByTestId("chat-image-popover");
    await user.click(await within(panel).findByRole("radio", { name: "Post 1, Morning coffee rit…" }));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.getByTestId("chat-image-mode")).toHaveAttribute("data-changed"));
    await user.type(screen.getByTestId("chat-composer"), "An image of a lime{Enter}");
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].image_defaults).toEqual({ model: "google/gemini-nano-banana-3", aspect: "4:5", aspect_picked: false, target: { kind: "post", post_id: "sp1" } });

    await user.click(screen.getByTestId("chat-image-mode"));
    await user.click(await within(await screen.findByTestId("chat-image-popover")).findByRole("radio", { name: "Chat only" }));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.getByTestId("chat-composer")).toBeEnabled());
    await user.type(screen.getByTestId("chat-composer"), "Another{Enter}");
    await waitFor(() => expect(sent).toHaveLength(2));
    expect((sent[1].image_defaults as Record<string, unknown>).target).toEqual({ kind: "chat" });
  });

  it("a result's Edit: that image in the composer, \"What should change?\"; the message goes with it as a photo", async () => {
    const user = userEvent.setup();
    const sent = serveImageTurn({ posts: POSTS, messages: [wire.agent("answer"), imageReply()] as WireSession["messages"] });
    renderChatPage(<PostDetailPage />);
    const card = await screen.findByTestId("action-image-result");
    await user.click(within(card).getByTestId("image-result-edit"));
    const field = screen.getByTestId("chat-composer");
    await waitFor(() => expect(field).toHaveFocus());
    expect(field).toHaveAttribute("placeholder", "What should change?");
    expect(screen.getAllByTestId("chat-attachment")).toHaveLength(1);
    await user.type(field, "make it darker{Enter}");

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({
      message: "make it darker", attachment_ids: ["cp1"],
      image_defaults: { model: "google/gemini-nano-banana-3", aspect: "match", edit_photo_id: "cp1" },
    });
    expect(sent[0].image).toBeUndefined();
    expect(sent[0].intent).toBeUndefined();
  });

  it("a post card's Generate image puts \"Create an image for post N\" in the composer", async () => {
    const user = userEvent.setup();
    serveImageTurn({ posts: POSTS, messages: [wire.agent("answer")] });
    renderChatPage(<PostDetailPage />);
    await screen.findByText("answer");
    // Generate with AI… in the card's Add media ▾ menu.
    await user.click((await screen.findAllByTestId("composer-media-menu"))[1]!);
    await user.click(await screen.findByTestId("composer-ai-image"));
    const field = screen.getByTestId("chat-composer");
    await waitFor(() => expect(field).toHaveValue("Create an image for post 2"));
    await waitFor(() => expect(field).toHaveFocus());
    expect(screen.queryByTestId("ai-image-dialog")).toBeNull();
  });

  it("a post card's Generate image after a result's Edit drops that Edit's image and its \"What should change?\"", async () => {
    const user = userEvent.setup();
    const sent = serveImageTurn({ posts: POSTS, messages: [wire.agent("answer"), imageReply()] as WireSession["messages"] });
    renderChatPage(<PostDetailPage />);
    await user.click(within(await screen.findByTestId("action-image-result")).getByTestId("image-result-edit"));
    const field = screen.getByTestId("chat-composer");
    await waitFor(() => expect(field).toHaveAttribute("placeholder", "What should change?"));
    await user.click((await screen.findAllByTestId("composer-media-menu"))[0]!);
    await user.click(await screen.findByTestId("composer-ai-image"));
    await waitFor(() => expect(field).toHaveValue("Create an image for post 1"));
    expect(field).not.toHaveAttribute("placeholder", "What should change?");
    expect(screen.queryAllByTestId("chat-attachment")).toHaveLength(0);
    await user.type(field, "{Enter}");

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].attachment_ids).toBeUndefined();
    expect((sent[0].image_defaults as Record<string, unknown>).edit_photo_id).toBeUndefined();
  });

  it("Auto with two posts and none selected says the image stays in the chat", async () => {
    const user = userEvent.setup();
    serveImageTurn({ posts: POSTS, messages: [wire.agent("answer")] });
    renderChatPage(<PostDetailPage />);
    await screen.findByText("answer");
    await user.click(screen.getByTestId("chat-image-mode"));
    const panel = await screen.findByTestId("chat-image-popover");
    expect(await within(panel).findByRole("radio", { name: "Auto, None selected, stays in chat" })).toBeChecked();
  });

  it("a plain message carries the remembered image model and shape", async () => {
    const user = userEvent.setup();
    localStorage.setItem("postory.ai_image.last_pick", JSON.stringify({ model: "google/gemini-nano-banana-3", aspect: "4:5" }));
    const sent = serveImageTurn({ posts: POSTS, messages: [wire.agent("answer")] });
    renderChatPage(<PostDetailPage />);
    await screen.findByText("answer");
    await user.type(screen.getByTestId("chat-composer"), "make a post about tea{Enter}");
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].image).toBeUndefined();
    expect(sent[0].image_defaults).toEqual({ model: "google/gemini-nano-banana-3", aspect: "4:5", aspect_picked: true });
  });

  it("sends a first message handed over from /app once, with the settings it was sent with", async () => {
    sessionStorage.setItem(`pending_message_${SESSION_ID}`, "A post about limes with an image");
    sessionStorage.setItem(`pending_image_defaults_${SESSION_ID}`, JSON.stringify({ model: "google/gemini-nano-banana-3", aspect: "16:9" }));
    const sent = serveImageTurn({});
    renderChatPage(<PostDetailPage />);

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({
      message: "A post about limes with an image",
      image_defaults: { model: "google/gemini-nano-banana-3", aspect: "16:9" },
    });
    expect(sent[0].image).toBeUndefined();
    expect(sessionStorage.getItem(`pending_image_defaults_${SESSION_ID}`)).toBeNull();
    expect(await screen.findByTestId("action-image-result")).toBeInTheDocument();
  });
});

/** A chat image (no post on the board), photo `n` of the chat (null: drawn after a Stop, not numbered yet). */
function chatImage(n: number | null) {
  const reply = imageReply();
  return { ...reply, cards: [{ ...reply.cards[0], photo_n: n, placed: null }] };
}

describe("an image card's Regenerate and Write a post fill the composer, never send", () => {
  it("Write a post puts \"Write a post for photo N\" in the composer; the user sends it", async () => {
    const user = userEvent.setup();
    const sent = serveImageTurn({ messages: [wire.agent("answer"), chatImage(2)] as WireSession["messages"] });
    renderChatPage(<PostDetailPage />);
    const card = await screen.findByTestId("action-image-result");
    await user.click(within(card).getByTestId("image-result-write-post"));
    const field = screen.getByTestId("chat-composer");
    await waitFor(() => expect(field).toHaveValue("Write a post for photo 2"));
    expect(sent).toHaveLength(0);

    await user.type(field, "{Enter}");
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ message: "Write a post for photo 2" });
    expect(sent[0].image).toBeUndefined();
    expect(sent[0].intent).toBeUndefined();
  });


  it("a shape picked after Regenerate filled the composer goes with its turn; × makes the words a message", async () => {
    const user = userEvent.setup();
    const sent = serveImageTurn({ messages: [wire.agent("answer"), chatImage(2)] as WireSession["messages"] });
    renderChatPage(<PostDetailPage />);
    await regenerate(user, await screen.findByTestId("action-image-result"));
    const field = screen.getByTestId("chat-composer");
    await waitFor(() => expect(field).toHaveValue("Regenerate photo 2"));
    await user.click(screen.getByTestId("chat-image-mode"));
    await user.click(await within(await screen.findByTestId("chat-image-popover")).findByRole("radio", { name: /Wide 16:9/ }));
    await user.keyboard("{Escape}");
    await user.type(field, "{Enter}");
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ intent: "generate_image", image: { prompt: "A cup of coffee", aspect: "16:9" } });

    await waitFor(() => expect(field).toBeEnabled());
    await regenerate(user, screen.getAllByTestId("action-image-result")[0]);
    await waitFor(() => expect(field).toHaveValue("Regenerate photo 2"));
    await user.click(screen.getByTestId("held-image-chip-drop"));
    expect(screen.queryByTestId("held-image-chip")).toBeNull();
    await user.type(field, "{Enter}");
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]).toMatchObject({ message: "Regenerate photo 2" });
    expect(sent[1].image).toBeUndefined();
  });


  it("a skill on the send makes Regenerate's words an ordinary message, so the skill applies", async () => {
    const user = userEvent.setup();
    server.use(http.get(api("/api/skills"), () => HttpResponse.json({ skills: [{
      id: "s-hook", slug: "hook-first", name: "Hook first", kind: "general", description: "Hook first.", instructions: "do it",
      always: false, order: 0, last_used_at: null, created_at: "2026-11-22T08:00:00Z", updated_at: "2026-11-22T08:00:00Z",
    }], limit: 50 })));
    const sent = serveImageTurn({ messages: [wire.agent("answer"), chatImage(2)] as WireSession["messages"] });
    renderChatPage(<PostDetailPage />);
    await regenerate(user, await screen.findByTestId("action-image-result"));
    const field = screen.getByTestId("chat-composer");
    await waitFor(() => expect(field).toHaveValue("Regenerate photo 2"));
    await user.type(field, " /hook");
    await user.click(within(await screen.findByTestId("skill-slash-menu")).getByRole("option", { name: /Hook first/ }));
    // The skill is its /slug in the text, drawn in the accent colour (no chip).
    await waitFor(() => expect(field).toHaveValue("Regenerate photo 2 /hook-first "));
    expect(within(screen.getByTestId("skill-text-mirror")).getByText("/hook-first")).toBeInTheDocument();
    expect(screen.queryByTestId("skill-chip")).toBeNull();
    await user.type(field, "{Enter}");

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ message: "Regenerate photo 2 /hook-first", skill_ids: ["s-hook"] });
    expect(sent[0].image).toBeUndefined();
    expect(sent[0].intent).toBeUndefined();
  });

  it("the field cleared drops Regenerate's turn: the same words typed again are an ordinary message", async () => {
    const user = userEvent.setup();
    const sent = serveImageTurn({ messages: [wire.agent("answer"), chatImage(2)] as WireSession["messages"] });
    renderChatPage(<PostDetailPage />);
    await regenerate(user, await screen.findByTestId("action-image-result"));
    const field = screen.getByTestId("chat-composer");
    await waitFor(() => expect(field).toHaveValue("Regenerate photo 2"));
    await user.clear(field);
    await user.type(field, "Regenerate photo 2{Enter}");

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ message: "Regenerate photo 2" });
    expect(sent[0].image).toBeUndefined();
    expect(sent[0].intent).toBeUndefined();
  });

  it("Try again on a failed image fills the composer; sent unchanged it is the same request again, edited an ordinary message", async () => {
    const user = userEvent.setup();
    const reply = imageReply();
    const failed = { ...reply, cards: [{
      ...reply.cards[0], chat_photo_id: null, photo_n: null, placed: null,
      generation: { id: "g1", status: "failed", error_code: "provider_error", credits_charged: 0, image_url: null },
    }] };
    const sent = serveImageTurn({ messages: [wire.agent("answer"), failed] as WireSession["messages"] });
    renderChatPage(<PostDetailPage />);
    await user.click(within(await screen.findByTestId("action-image-result")).getByTestId("image-result-retry"));
    const field = screen.getByTestId("chat-composer");
    await waitFor(() => expect(field).toHaveValue("Try the image again"));
    expect(sent).toHaveLength(0);

    await user.type(field, "{Enter}");
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({
      intent: "generate_image",
      image: { prompt: "A cup of coffee", model: "google/gemini-nano-banana-3", source: "result_try_again" },
    });

    await waitFor(() => expect(field).toBeEnabled());
    await user.click(within(screen.getAllByTestId("action-image-result")[0]!).getByTestId("image-result-retry"));
    await waitFor(() => expect(field).toHaveValue("Try the image again"));
    await user.type(field, " in blue{Enter}");
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]).toMatchObject({ message: "Try the image again in blue" });
    expect(sent[1].image).toBeUndefined();
    expect(sent[1].intent).toBeUndefined();
  });

  it("with no number yet, Write a post puts the photo itself in the composer, never a blank \"photo \"", async () => {
    const user = userEvent.setup();
    const sent = serveImageTurn({ messages: [wire.agent("answer"), chatImage(null)] as WireSession["messages"] });
    renderChatPage(<PostDetailPage />);
    await user.click(within(await screen.findByTestId("action-image-result")).getByTestId("image-result-write-post"));
    const field = screen.getByTestId("chat-composer");
    await waitFor(() => expect(field).toHaveValue("Write a post for this photo"));
    expect(screen.getAllByTestId("chat-attachment")).toHaveLength(1);
    await user.type(field, "{Enter}");

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ message: "Write a post for this photo", attachment_ids: ["cp1"] });
    expect(sent[0].image).toBeUndefined();
  });
});
