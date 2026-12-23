/** A user message's photos in the transcript: numbered, a placeholder past 30 days, the viewer's Delete and Save to library. */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { ChatVideoActionsProvider } from "@/components/chat/cards/ChatVideoActionsContext";
import { MessageList } from "@/components/chat/MessageList";
import { useChatPhotoViewerOpen } from "@/components/chat/attachments/ChatPhotoDialog";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { renderWithAuth } from "@/test/render/auth";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { backendIso } from "@/test/support/time";
import type { ChatMessage, ChatPhoto } from "@/types/session";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/components/chat/tips/useTipEngine", () => ({
  useTipEngine: () => ({ activeTip: null, tipInsertIndex: null, dismissTip: vi.fn() }),
}));

const TS = backendIso();
const photo = (n: number, extra: Partial<ChatPhoto> = {}): ChatPhoto => ({ id: `p${n}`, n, url: `https://cdn.test/p${n}.jpg`, width: 4, height: 3, expired: false, ...extra });

describe("MessageList photos", () => {
  it("numbers a message's photos and shows one past its 30 days as a placeholder", () => {
    const messages: ChatMessage[] = [
      { type: "user", content: "caption these", timestamp: TS, attachments: [photo(1), photo(2), photo(3, { url: null, expired: true })] },
    ];
    renderWithAuth(<MessageList messages={messages} />);

    // Numbered in their names (tooltip, label, viewer title), never stamped on the picture.
    expect(within(screen.getByTestId("message-photos")).getAllByRole("button", { name: /^Open / }).map((b) => b.getAttribute("aria-label"))).toEqual(["Open Photo 1", "Open Photo 2"]);
    expect(screen.queryByTestId("message-photo-badge")).not.toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Photo 2" })).toHaveAttribute("src", "https://cdn.test/p2.jpg");
    expect(screen.getByTestId("message-photo-expired")).toHaveTextContent("This file was removed");
    expect(screen.getByText("caption these")).toBeInTheDocument();
  });

  it("names the element that brought a photo; one still going out opens nothing", async () => {
    const element = { slug: "logo", name: "Logo" };
    renderWithAuth(
      <MessageList
        messages={[{ type: "user", content: "with @logo", timestamp: TS, attachments: [photo(1), photo(2, { element })] }]}
        pendingMessage={{ content: "again @logo", timestamp: TS, photos: [photo(5)], elementPhotos: [{ id: "a1", url: "https://cdn.test/a1.png", element, preview: true }] }}
      />,
    );
    expect(screen.getAllByRole("button", { name: /^Open / }).map((b) => b.getAttribute("aria-label")))
      .toEqual(["Open Photo 1", "Open Photo 2 · @logo", "Open Photo 5"]);
    expect(screen.getByRole("img", { name: "Photo · @logo" })).toHaveAttribute("src", "https://cdn.test/a1.png");
    await userEvent.click(screen.getByRole("button", { name: "Open Photo 2 · @logo" }));
    expect(within(await screen.findByTestId("chat-photo-dialog")).getByRole("heading", { name: "Photo 2 · @logo" })).toBeInTheDocument();
  });

  it("draws a message of photos alone with no empty text or copy button", () => {
    renderWithAuth(<MessageList messages={[{ type: "user", content: "", timestamp: TS, attachments: [photo(4)] }]} />);
    expect(screen.getByRole("button", { name: "Open Photo 4" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy text" })).not.toBeInTheDocument();
    expect(screen.queryByText("you ›")).not.toBeInTheDocument();
  });

  it("opens the viewer and deletes the photo from it", async () => {
    const user = userEvent.setup();
    const onDeletePhoto = vi.fn(async () => {});
    renderWithAuth(<MessageList messages={[{ type: "user", content: "hi", timestamp: TS, attachments: [photo(1)] }]} onDeletePhoto={onDeletePhoto} />);

    await user.click(screen.getByRole("button", { name: "Open Photo 1" }));
    const dialog = await screen.findByTestId("chat-photo-dialog");
    expect(within(dialog).getByRole("heading", { name: "Photo 1" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Download" })).toBeInTheDocument();
    // A photo the user sent has no generated image's details column.
    expect(within(dialog).queryByTestId("generated-image-info")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Delete from chat" }));

    expect(onDeletePhoto).toHaveBeenCalledWith(expect.objectContaining({ id: "p1" }));
    await waitFor(() => expect(screen.queryByTestId("chat-photo-dialog")).not.toBeInTheDocument());
  });

  it("offers a background on a sent image where the message box can take it", () => {
    const messages: ChatMessage[] = [{ type: "user", content: "hi", timestamp: TS, attachments: [photo(1)] }];
    const { unmount } = renderWithAuth(<MessageList messages={messages} />);
    expect(screen.queryByTestId("message-photo-backdrop")).not.toBeInTheDocument();
    unmount();
    renderWithAuth(<ChatVideoActionsProvider value={{ sessionId: "s1", reload: vi.fn(), compose: vi.fn() }}><MessageList messages={messages} /></ChatVideoActionsProvider>);
    expect(screen.getByTestId("message-photo-backdrop")).toHaveAccessibleName(/Put on a background/);
  });

  it("has no Delete where the chat cannot be changed", async () => {
    const user = userEvent.setup();
    renderWithAuth(<MessageList messages={[{ type: "user", content: "hi", timestamp: TS, attachments: [photo(1)] }]} />);
    await user.click(screen.getByRole("button", { name: "Open Photo 1" }));
    const dialog = await screen.findByTestId("chat-photo-dialog");
    expect(within(dialog).queryByRole("button", { name: "Delete from chat" })).not.toBeInTheDocument();
  });

  it("shows the photos of a turn still sending, unnumbered", () => {
    renderWithAuth(<MessageList messages={[]} pendingMessage={{ content: "", timestamp: TS, photos: [{ id: "x", url: "https://cdn.test/x.jpg" }] }} />);
    const pending = screen.getByTestId("message-photos");
    expect(within(pending).getByRole("img", { name: "Photo" })).toHaveAttribute("src", "https://cdn.test/x.jpg");
    expect(within(pending).getByRole("button", { name: "Open Photo" })).toBeInTheDocument();
  });

  it("keeps Delete off while the agent's turn runs, Download on; Delete comes back when it ends", async () => {
    const user = userEvent.setup();
    const onDeletePhoto = vi.fn(async () => {});
    const messages: ChatMessage[] = [{ type: "user", content: "hi", timestamp: TS, attachments: [photo(1)] }];
    const view = renderWithAuth(<MessageList messages={messages} onDeletePhoto={onDeletePhoto} isProcessing />);

    await user.click(screen.getByRole("button", { name: "Open Photo 1" }));
    const dialog = await screen.findByTestId("chat-photo-dialog");
    expect(within(dialog).getByRole("button", { name: "Delete from chat" })).toBeDisabled();
    expect(within(dialog).getByTestId("chat-photo-delete-wait")).toHaveTextContent("Available when the agent finishes");
    expect(within(dialog).getByRole("button", { name: "Download" })).toBeEnabled();
    await user.click(within(dialog).getByRole("button", { name: "More actions" }));
    expect(await screen.findByRole("menuitem", { name: "Save to library" })).not.toHaveAttribute("aria-disabled");
    await user.keyboard("{Escape}");

    view.rerender(<MessageList messages={messages} onDeletePhoto={onDeletePhoto} isProcessing={false} />);
    expect(within(screen.getByTestId("chat-photo-dialog")).getByRole("button", { name: "Delete from chat" })).toBeEnabled();
    expect(screen.queryByTestId("chat-photo-delete-wait")).not.toBeInTheDocument();
  });

  it("tells the page while a viewer is open, so the Studio holds its posts sheet until it closes", async () => {
    const user = userEvent.setup();
    function Probe() {
      return <span data-testid="viewer-open">{String(useChatPhotoViewerOpen())}</span>;
    }
    const messages: ChatMessage[] = [{ type: "user", content: "hi", timestamp: TS, attachments: [photo(1)] }];
    renderWithAuth(<><MessageList messages={messages} onDeletePhoto={vi.fn(async () => {})} /><Probe /></>);
    expect(screen.getByTestId("viewer-open")).toHaveTextContent("false");

    await user.click(screen.getByRole("button", { name: "Open Photo 1" }));
    await screen.findByTestId("chat-photo-dialog");
    expect(screen.getByTestId("viewer-open")).toHaveTextContent("true");

    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.getByTestId("viewer-open")).toHaveTextContent("false"));
  });

  it("saves the photo to the library: saved, already there, or no room with the way to the library", async () => {
    const { toast } = await import("sonner");
    const answers = [
      HttpResponse.json({ id: "a1", duplicate: false }),
      HttpResponse.json({ id: "a1", duplicate: true }),
      HttpResponse.json({ detail: { code: "media_library_full", metric: "library_bytes", message: "full" } }, { status: 429 }),
    ];
    server.use(http.post(api("/api/chat-attachments/p1/save-to-library"), () => answers.shift()!));
    const user = userEvent.setup();
    renderWithAuth(<MessageList messages={[{ type: "user", content: "hi", timestamp: TS, attachments: [photo(1)] }]} />);
    await user.click(screen.getByRole("button", { name: "Open Photo 1" }));
    const more = within(await screen.findByTestId("chat-photo-dialog")).getByRole("button", { name: "More actions" });
    // Save to library is in the viewer's ⋯.
    const save = async () => {
      await user.click(more);
      await user.click(await screen.findByRole("menuitem", { name: "Save to library" }));
    };

    await save();
    await waitFor(() => expect(toast.success).toHaveBeenLastCalledWith("Saved to your library", expect.anything()));
    await save();
    await waitFor(() => expect(toast.success).toHaveBeenLastCalledWith("Already in your library", expect.anything()));
    await save();
    await waitFor(() => expect(toast.error).toHaveBeenLastCalledWith(
      "Your media library is full",
      expect.objectContaining({ action: expect.objectContaining({ label: "Open library" }) }),
    ));
  });
});
