/**
 * Photos in the Studio chat on the real page: a first
 * turn of photos alone handed over from /app, and a photos-only send from the
 * composer — never the empty-Send Recreate. Only HTTP and the upload are faked.
 */
import { http, HttpResponse } from "msw";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { uploadChatPhoto } from "@/services/chatAttachments";
import { jpegFile } from "@/test/fakes/files";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";

import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, wire, wireSession, wireTask, type WireSession } from "./chatTestKit";

vi.mock("@/services/chatAttachments", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/chatAttachments")>()),
  uploadChatPhoto: vi.fn(),
}));
vi.mock("@/lib/imageProcessing", () => ({ processImage: vi.fn(async (file: File) => file) }));
vi.setConfig({ testTimeout: 30_000 });

const PHOTO = { id: "c0ffee00-0000-4000-8000-000000000001", url: "https://cdn.test/u/chat/1.jpg" };

beforeEach(() => {
  setRouteParams({ id: SESSION_ID });
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:local") });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
  vi.mocked(uploadChatPhoto).mockReset().mockResolvedValue({ ...PHOTO, mime_type: "image/jpeg", file_size: 900, width: 8, height: 6 });
});
afterEach(() => {
  Reflect.deleteProperty(URL, "createObjectURL");
  Reflect.deleteProperty(URL, "revokeObjectURL");
});

/** The server side of one turn: the send's body, and a transcript that echoes its turn id on a bubble with the photo. */
function serveTurn(before: WireSession["messages"] = []) {
  const sent: Record<string, unknown>[] = [];
  let reads = 0;
  const transcript = () => {
    const body = sent[0];
    if (!body) return wireSession({ messages: before });
    const bubble = {
      ...wire.user(String(body.message ?? "")),
      attachments: [{ id: PHOTO.id, n: 1, url: PHOTO.url, width: 8, height: 6, expired: false }],
      client_turn_id: body.client_turn_id,
    };
    return wireSession({ messages: [...before, bubble, wire.agent("I see a sunrise.")] });
  };
  server.use(
    http.get(api(`/api/sessions/${SESSION_ID}`), () => { reads++; return HttpResponse.json(transcript()); }),
    http.get(api(`/api/sessions/${SESSION_ID}/task`), () => HttpResponse.json(sent.length && reads < 3 ? wireTask("processing") : wireTask("completed"))),
    http.post(api(`/api/sessions/${SESSION_ID}/messages`), async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ task_id: "t1", session: wireSession({ messages: before }) });
    }),
  );
  return sent;
}

describe("photos in the Studio chat", () => {
  it("sends a first turn of photos alone handed over from /app, and shows it numbered once", async () => {
    sessionStorage.setItem(`pending_message_${SESSION_ID}`, "");
    sessionStorage.setItem(`pending_attachments_${SESSION_ID}`, JSON.stringify([PHOTO]));
    const sent = serveTurn();

    renderChatPage(<PostDetailPage />);
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ message: "", attachment_ids: [PHOTO.id], client_turn_id: expect.any(String) });
    expect(sent[0]).not.toHaveProperty("intent");
    expect(sessionStorage.getItem(`pending_attachments_${SESSION_ID}`)).toBeNull();

    await screen.findByText("I see a sunrise.");
    // The server's bubble replaced the page's own: one photo, numbered.
    expect(screen.getAllByTestId("message-photos")).toHaveLength(1);
    expect(within(screen.getByTestId("message-photos")).getByRole("button", { name: "Open Photo 1" })).toBeInTheDocument();
  });

  it("sends photos alone from the composer, never as the empty-Send Recreate", async () => {
    const user = userEvent.setup();
    const sent = serveTurn([wire.user("earlier"), wire.agent("answer")]);
    renderChatPage(<PostDetailPage />);
    await screen.findByText("answer");

    await user.upload(screen.getByTestId("chat-attach-input"), jpegFile(1000, "sunrise.jpg"));
    const strip = await screen.findByTestId("chat-attachments");
    await waitFor(() => expect(within(strip).getByTestId("chat-attachment")).toHaveAttribute("data-status", "ready"));

    await user.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ message: "", attachment_ids: [PHOTO.id], client_turn_id: expect.any(String) });
    expect(sent[0].intent).toBeUndefined();
    expect(screen.queryByTestId("chat-attachments")).not.toBeInTheDocument();
    await screen.findByText("I see a sunrise.");
    expect(within(screen.getByTestId("message-photos")).getByRole("button", { name: "Open Photo 1" })).toBeInTheDocument();
  });

  // A failed send stays in the chat as "Not sent." (Try again, Edit); the composer is not refilled.
  function serveFailingFirstSend(sent: Record<string, unknown>[]) {
    server.use(
      http.get(api(`/api/sessions/${SESSION_ID}`), () => HttpResponse.json(wireSession({ messages: [wire.agent("answer")] }))),
      http.get(api(`/api/sessions/${SESSION_ID}/task`), () => HttpResponse.json(wireTask(sent.length >= 2 ? "processing" : "completed"))),
      http.post(api(`/api/sessions/${SESSION_ID}/messages`), async ({ request }) => {
        sent.push((await request.json()) as Record<string, unknown>);
        return sent.length === 1
          ? HttpResponse.json({ detail: "boom" }, { status: 500 })
          : HttpResponse.json({ task_id: "t1", session: wireSession({ messages: [wire.agent("answer")] }) });
      }),
    );
  }

  async function sendCaptionThatFails(user: ReturnType<typeof userEvent.setup>) {
    renderChatPage(<PostDetailPage />);
    await screen.findByText("answer");
    await user.upload(screen.getByTestId("chat-attach-input"), jpegFile(1000, "sunrise.jpg"));
    await waitFor(() => expect(screen.getByTestId("chat-attachment")).toHaveAttribute("data-status", "ready"));
    const field = screen.getByPlaceholderText(/Ask to refine/);
    await user.type(field, "Caption this");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await screen.findByText("Not sent.");
    return field;
  }

  it("a failed send stays as Not sent.; Try again sends it once with its photo, the composer left empty", async () => {
    const user = userEvent.setup();
    const sent: Record<string, unknown>[] = [];
    serveFailingFirstSend(sent);
    const field = await sendCaptionThatFails(user);

    expect(field).toHaveValue("");
    expect(screen.queryByTestId("chat-attachment")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]).toMatchObject({ message: "Caption this", attachment_ids: [PHOTO.id] });
    expect(field).toHaveValue("");
  });

  it("a failed send's Edit moves its words and photo into the composer and drops the bubble", async () => {
    const user = userEvent.setup();
    const sent: Record<string, unknown>[] = [];
    serveFailingFirstSend(sent);
    const field = await sendCaptionThatFails(user);

    await user.click(screen.getByRole("button", { name: "Edit" }));
    await waitFor(() => expect(field).toHaveValue("Caption this"));
    expect(screen.getByTestId("chat-attachment")).toHaveAttribute("data-status", "ready");
    expect(screen.queryByText("Not sent.")).not.toBeInTheDocument();
    expect(sent).toHaveLength(1);
  });

  it("another message sent past a failed one puts its words and photo back in the composer", async () => {
    const user = userEvent.setup();
    const sent: Record<string, unknown>[] = [];
    serveFailingFirstSend(sent);
    const field = await sendCaptionThatFails(user);

    await user.type(field, "Something else{Enter}");
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]).toMatchObject({ message: "Something else" });
    expect(sent[1].attachment_ids ?? []).toEqual([]);
    await waitFor(() => expect(field).toHaveValue("Caption this"));
    expect(screen.getByTestId("chat-attachment")).toHaveAttribute("data-status", "ready");
    expect(screen.queryByText("Not sent.")).not.toBeInTheDocument();
  });

  it("keeps Send waiting while a photo uploads", async () => {
    let finish: (v: Awaited<ReturnType<typeof uploadChatPhoto>>) => void = () => {};
    vi.mocked(uploadChatPhoto).mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    const user = userEvent.setup();
    serveTurn([wire.agent("answer")]);
    renderChatPage(<PostDetailPage />);
    await screen.findByText("answer");

    await user.upload(screen.getByTestId("chat-attach-input"), jpegFile());
    await waitFor(() => expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled());
    finish({ ...PHOTO, mime_type: "image/jpeg", file_size: 900, width: 8, height: 6 });
    await waitFor(() => expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled());
  });
});

