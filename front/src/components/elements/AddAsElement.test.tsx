/**
 * "Add as element" on a photo or video: a chat photo goes to Media first,
 * then the element form opens with it attached; "Add to existing" puts it on an element with room and
 * refuses a full one (4 files) by name; the create is counted by its source.
 */
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { describe, expect, it, vi } from "vitest";

import { MessageList } from "@/components/chat/MessageList";
import { MediaTile } from "@/components/media/MediaTile";
import { AddAsElementDialog } from "./AddAsElementDialog";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWithAuth } from "@/test/render/auth";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { backendIso } from "@/test/support/time";
import type { MediaAsset } from "@/services/mediaLibrary";
import type { ChatPhoto } from "@/types/session";

vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), info: vi.fn() }) }));
vi.mock("@/components/chat/tips/useTipEngine", () => ({
  useTipEngine: () => ({ activeTip: null, tipInsertIndex: null, dismissTip: vi.fn() }),
}));
const capture = vi.hoisted(() => vi.fn());
vi.mock("@/lib/analytics", () => ({ default: { capture } }));

const TS = backendIso();
const PHOTO: ChatPhoto = { id: "p1", n: 1, url: "https://cdn.test/p1.jpg", width: 4, height: 3, expired: false };
const ASSET = {
  id: "asset-1", url: "https://cdn.test/asset-1.jpg", media_type: "image", mime_type: "image/jpeg", file_size: 1000,
  file_name: "mia.jpg", folder_id: null, width: 400, height: 300, duration_seconds: null, alt_text: null,
  created_at: TS, last_used_at: null, used_in_posts: 0, posts: [], source: "upload", duplicate: false,
  keep_in_library: true, auto_delete_at: null, ai: null,
} as unknown as MediaAsset;
const file = (id: string) => ({ asset_id: id, url: `https://cdn.test/${id}.jpg`, width: 4, height: 3, alt_text: null, available: true });
const element = (id: string, name: string, files: string[]) => ({
  id, slug: id, name, category: "character", text: "", images: files.map(file), order: 0, last_used_at: null,
  created_at: TS, updated_at: TS,
});

function withElements(items: unknown[]) {
  server.use(
    http.get(api("/api/elements"), () => HttpResponse.json({ items, limit: 100 })),
    http.get(api("/api/skills"), () => HttpResponse.json({ skills: [], limit: 50 })),
    // The form steps a derived command past the connectors' too.
    http.get(api("/api/tool-connectors/catalog"), () => HttpResponse.json({ entries: [] })),
    http.get(api("/api/tool-connectors/connections"), () => HttpResponse.json({ connections: [], limit: 10 })),
  );
}

const openFromChatPhoto = async () => {
  const user = userEvent.setup();
  renderWithAuth(<MessageList messages={[{ type: "user", content: "hi", timestamp: TS, attachments: [PHOTO] }]} />);
  await user.click(screen.getByRole("button", { name: "Add as element: Photo 1" }));
  return { user, dialog: await screen.findByTestId("add-as-element") };
};

describe("Add as element", () => {
  it("from a chat photo: saved to Media, then a new element with it attached, counted as chat_media", async () => {
    const requests = captureRequests();
    withElements([]);
    server.use(
      http.post(api("/api/chat-attachments/p1/save-to-library"), () => HttpResponse.json(ASSET)),
      http.post(api("/api/elements"), () => HttpResponse.json(element("mia", "Mia", ["asset-1"]), { status: 201 })),
    );
    const { user, dialog } = await openFromChatPhoto();
    expect(within(dialog).getAllByTestId("element-image")).toHaveLength(1);
    // No "Add to existing" with no element yet.
    expect(within(dialog).queryByTestId("add-as-element-existing-tab")).toBeNull();
    await user.type(within(dialog).getByTestId("element-name"), "Mia");
    expect(within(dialog).getByTestId("element-save-reason")).toHaveTextContent("Pick a category");
    await user.click(within(dialog).getByTestId("element-category"));
    await user.click(await screen.findByTestId("element-category-character"));
    expect(within(dialog).getByTestId("element-character-hint")).toHaveTextContent(/A photo of a real person works too: make their videos with HappyWan/);
    await user.click(within(dialog).getByTestId("element-save"));
    await waitFor(() => expect(screen.queryByTestId("add-as-element")).toBeNull());
    const [post] = (await requests.matching("/api/elements")).filter((r) => r.method === "POST");
    expect(post.jsonBody).toEqual({ name: "Mia", text: "", category: "character", asset_ids: ["asset-1"] });
    expect(capture).toHaveBeenCalledWith("element_created", { category: "character", source: "chat_media" });
    expect(toast.success).toHaveBeenCalledWith("Saved as @mia");
  });

  it("to an existing element with room, beside its files; then its form shows them all, the old one there to remove", async () => {
    const requests = captureRequests();
    withElements([
      element("full", "Full", ["a", "b", "c", "d"]), element("has", "Has", ["asset-1"]), element("room", "Room", ["a"]),
      { ...element("cta", "Sale CTA", []), category: "other", text: "20% off" },
    ]);
    server.use(
      http.post(api("/api/chat-attachments/p1/save-to-library"), () => HttpResponse.json(ASSET)),
      http.put(api("/api/elements/:id"), () => HttpResponse.json({ ...element("room", "Room", ["a", "asset-1"]), skills_rewritten: 0 })),
    );
    const { user, dialog } = await openFromChatPhoto();
    await user.click(await within(dialog).findByTestId("add-as-element-existing-tab"));
    const options = within(dialog).getByTestId("add-as-element-options");
    expect(within(options).getByRole("radio", { name: /Full/ })).toBeDisabled();
    expect(options).toHaveTextContent("@full · full: 4 of 4 files");
    expect(within(options).getByRole("radio", { name: /Has/ })).toBeDisabled();
    expect(options).toHaveTextContent("@has · already has this file");
    // Other takes anything, a photo too.
    expect(within(options).getByRole("radio", { name: /Sale CTA/ })).toBeEnabled();
    expect(within(dialog).getByTestId("add-as-element-reason")).toHaveTextContent("Pick an element");
    expect(within(dialog).getByTestId("add-as-element-add")).toBeDisabled();
    // It adds, never replaces: the list and the button say so.
    expect(within(dialog).getByTestId("add-as-element-adds")).toHaveTextContent("nothing is replaced");
    expect(options).toHaveTextContent("@room · 1 of 4 files · this becomes file 2");
    await user.click(within(options).getByRole("radio", { name: /Room/ }));
    expect(within(dialog).getByTestId("add-as-element-add")).toHaveTextContent("Add as file 2 of Room");
    await user.click(within(dialog).getByTestId("add-as-element-add"));
    const [put] = (await requests.matching("/api/elements/room")).filter((r) => r.method === "PUT");
    expect(put.jsonBody).toEqual({ asset_ids: ["a", "asset-1"] });
    // The dialog stays: the element's form with both files and a line that nothing was replaced.
    expect(await within(dialog).findByTestId("add-as-element-added")).toHaveTextContent("Added to @room — it now has 2 files. Nothing was replaced");
    expect(within(dialog).getByRole("heading", { name: "Edit @room" })).toBeInTheDocument();
    expect(within(dialog).queryByTestId("add-as-element-existing-tab")).toBeNull();
    const files = within(dialog).getAllByTestId("element-image");
    expect(files).toHaveLength(2);
    await user.click(within(files[0]).getByTestId("element-image-remove"));
    await user.click(within(dialog).getByTestId("element-save"));
    await waitFor(() => expect(screen.queryByTestId("add-as-element")).toBeNull());
    const puts = (await requests.matching("/api/elements/room")).filter((r) => r.method === "PUT");
    expect(puts).toHaveLength(2);
    expect(puts[1].jsonBody).toEqual(expect.objectContaining({ asset_ids: ["asset-1"] }));
    expect(toast.success).toHaveBeenCalledWith("Saved @room");
  });

  it("a character sheet's Save as character starts the new element on Character, the sheet in it", async () => {
    withElements([]);
    renderWithAuth(<AddAsElementDialog asset={ASSET} category="character" onOpenChange={vi.fn()} source="chat_media" />);
    const dialog = await screen.findByTestId("add-as-element");
    expect(await within(dialog).findByTestId("element-character-hint")).toBeInTheDocument();
    expect(within(dialog).getAllByTestId("element-image")).toHaveLength(1);
  });

  it("a full library says so and opens nothing", async () => {
    withElements([]);
    server.use(http.post(api("/api/chat-attachments/p1/save-to-library"), () =>
      HttpResponse.json({ detail: "Full.", code: "media_library_full" }, { status: 429 })));
    const user = userEvent.setup();
    renderWithAuth(<MessageList messages={[{ type: "user", content: "hi", timestamp: TS, attachments: [PHOTO] }]} />);
    await user.click(screen.getByRole("button", { name: "Add as element: Photo 1" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Your media library is full", expect.anything()));
    expect(screen.queryByTestId("add-as-element")).toBeNull();
  });

  it("a Media tile has it on hover and in its Create menu", async () => {
    const onAddAsElement = vi.fn();
    const user = userEvent.setup();
    renderWithAuth(
      <ul>
        <MediaTile asset={ASSET} selected={false} order={0} deleting={false} deleteFailed={false} onToggle={vi.fn()} onRetryDelete={vi.fn()}
          onDelete={vi.fn()} create={{ canCreatePost: true, onCreatePost: vi.fn(), onCreateInStudio: vi.fn(), onAddAsElement }} />
      </ul>,
    );
    await user.click(screen.getByRole("button", { name: "Add as element: mia.jpg" }));
    expect(onAddAsElement).toHaveBeenCalledTimes(1);
    await user.click(screen.getByTestId("media-tile-create"));
    await user.click(await screen.findByTestId("media-create-element"));
    expect(onAddAsElement).toHaveBeenCalledTimes(2);
  });

  it("a video: a character, prop or location says Photos only, and only a brand or other element can take it", async () => {
    withElements([
      element("mia", "Mia", ["a"]), { ...element("logo", "Logo", ["b"]), category: "brand" },
      { ...element("cta", "Sale CTA", []), category: "other", text: "20% off" },
    ]);
    const VIDEO = { ...ASSET, id: "clip-1", url: "https://cdn.test/clip-1.mp4", media_type: "video", mime_type: "video/mp4", file_name: "clip.mp4" } as unknown as MediaAsset;
    const user = userEvent.setup();
    renderWithAuth(<AddAsElementDialog asset={VIDEO} onOpenChange={vi.fn()} source="library" />);
    const dialog = await screen.findByTestId("add-as-element");
    expect(within(dialog).getByTestId("element-video-mark")).toBeInTheDocument();
    await user.click(within(dialog).getByTestId("element-category"));
    for (const kind of ["character", "prop", "location"]) {
      const option = await screen.findByTestId(`element-category-${kind}`);
      expect(option).toHaveAttribute("data-disabled");
      expect(option).toHaveTextContent("Photos only");
    }
    expect(screen.getByTestId("element-category-brand")).not.toHaveAttribute("data-disabled");
    expect(screen.getByTestId("element-category-other")).not.toHaveAttribute("data-disabled");
    await user.keyboard("{Escape}");
    await user.click(within(dialog).getByTestId("add-as-element-existing-tab"));
    const options = within(dialog).getByTestId("add-as-element-options");
    expect(within(options).queryByRole("radio", { name: /Mia/ })).toBeNull();
    expect(within(options).getByRole("radio", { name: /Logo/ })).toBeEnabled();
    expect(within(options).getByRole("radio", { name: /Sale CTA/ })).toBeEnabled();
  });

  it("an audio: the form starts on Voice with the sample to play, saved as a voice; only a voice with no sample is offered", async () => {
    withElements([
      element("mia", "Mia", ["a"]),
      { ...element("maya-voice", "Maya voice", []), category: "voice", text: "Warm, low" },
      { ...element("leo-voice", "Leo voice", []), category: "voice", images: [{ ...file("s"), media_type: "audio", file_name: "leo.mp3" }] },
    ]);
    const requests = captureRequests();
    server.use(http.post(api("/api/elements"), () => HttpResponse.json({ ...element("max-voice", "Max voice", []), category: "voice" }, { status: 201 })));
    const AUDIO = {
      ...ASSET, id: "voice-1", url: "https://cdn.test/voice-1.mp3", media_type: "audio", mime_type: "audio/mpeg",
      file_name: "max.mp3", width: null, height: null, duration_seconds: 6,
    } as unknown as MediaAsset;
    const user = userEvent.setup();
    renderWithAuth(<AddAsElementDialog asset={AUDIO} onOpenChange={vi.fn()} source="library" />);
    const dialog = await screen.findByTestId("add-as-element");
    expect(within(dialog).getByTestId("element-category")).toHaveTextContent("Voice");
    const sample = within(dialog).getByTestId("element-voice-file");
    expect(within(sample).getByRole("button", { name: "Play max.mp3" })).toBeInTheDocument();
    expect(within(sample).getByTestId("audio-duration")).toHaveTextContent(/^0:06$/);
    expect(within(dialog).queryByRole("img")).toBeNull();
    await user.click(within(dialog).getByTestId("add-as-element-existing-tab"));
    const options = within(dialog).getByTestId("add-as-element-options");
    expect(within(options).queryByRole("radio", { name: /Mia/ })).toBeNull();
    expect(within(options).queryByRole("radio", { name: /Leo voice/ })).toBeNull();
    expect(within(options).getByRole("radio", { name: /Maya voice/ })).toHaveTextContent("@maya-voice · no voice sample yet");
    await user.click(within(dialog).getByRole("tab", { name: "New element" }));
    await user.type(within(dialog).getByTestId("element-name"), "Max voice");
    await user.click(within(dialog).getByTestId("element-save"));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Saved as @max-voice"));
    const [post] = (await requests.matching("/api/elements")).filter((r) => r.method === "POST");
    expect(post.jsonBody).toEqual({ name: "Max voice", text: "", category: "voice", asset_ids: ["voice-1"] });
  });
});
