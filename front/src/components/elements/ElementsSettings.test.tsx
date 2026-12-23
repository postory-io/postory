/**
 * Settings → Elements (the gallery of): the tiles, category tabs and the search
 * behind its icon, the form's create and edit (the live command, why Save is off), each coded
 * refusal at its field, duplicate, delete, the empty state's examples, `?edit=<id>` and the rename toast.
 */
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { afterEach, describe, expect, it, vi } from "vitest";

import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { ElementsSettings } from "./ElementsSettings";
import { cleanElementSlug, hexColor, slugifyElementName } from "./elementText";

vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), info: vi.fn() }) }));
const capture = vi.hoisted(() => vi.fn());
vi.mock("@/lib/analytics", () => ({ default: { capture } }));

const image = (id: string, available = true) => ({
  asset_id: id, url: available ? `https://media.test/${id}.png` : null, width: 400, height: 200, alt_text: null, available,
});

function wireItem(id: string, slug: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    id, slug, name, text: "", images: [] as unknown[], order: 0, last_used_at: null,
    category: (extra.images as unknown[] | undefined)?.length ? "prop" : "other",
    created_at: "2026-11-30T08:00:00Z", updated_at: "2026-11-30T08:00:00Z", ...extra,
  };
}

type WireItem = ReturnType<typeof wireItem>;

const COLOR = wireItem("b-color", "brand-color", "Brand color", { text: "#C8553D" });
const LOGO = wireItem("b-logo", "logo", "Logo", { images: [image("a-1"), image("a-2")] });

function mount(items: WireItem[], handlers: Parameters<typeof server.use> = []) {
  server.use(
    ...handlers,
    http.get(api("/api/elements"), () => HttpResponse.json({ items, limit: 100 })),
    // The form steps a derived command past the connectors' too.
    http.get(api("/api/tool-connectors/catalog"), () => HttpResponse.json({ entries: [] })),
    http.get(api("/api/tool-connectors/connections"), () => HttpResponse.json({ connections: [], limit: 10 })),
  );
  return renderWith(<ElementsSettings />, { auth: { user: makeUser() } });
}

const refuse = (method: "post" | "put", path: string, status: number, code: string) =>
  http[method](api(path), () => HttpResponse.json({ detail: "No.", code }, { status }));

const tileOf = async (name: string) =>
  (await screen.findAllByTestId("element-tile")).find((tile) => within(tile).queryByText(name))!;

/** The form's category: always the user's to pick. */
const pickCategory = async (user: ReturnType<typeof userEvent.setup>, category: string) => {
  await user.click(screen.getByTestId("element-category"));
  await user.click(await screen.findByTestId(`element-category-${category}`));
};

const menuAction = async (user: ReturnType<typeof userEvent.setup>, name: string, testId: string) => {
  await user.click(within(await tileOf(name)).getByTestId("element-tile-more"));
  await user.click(await screen.findByTestId(testId));
};

afterEach(() => {
  window.history.replaceState(null, "", "/");
  capture.mockClear();
});

describe("brand text", () => {
  it("derives a command that starts with a letter", () => {
    expect(slugifyElementName("Brand name")).toBe("brand-name");
    expect(slugifyElementName("Логотип")).toBe("lohotyp");
    expect(slugifyElementName("3D logo")).toBe("element-3d-logo");
    expect(cleanElementSlug("$50 Off")).toBe("off");
  });

  it("reads a color only when it is the whole text", () => {
    expect(hexColor(" #C8553D ")).toBe("#C8553D");
    expect(hexColor("#fff")).toBe("#fff");
    expect(hexColor("#C8553D and white")).toBeNull();
    expect(hexColor("#12345")).toBeNull();
  });
});

describe("the elements gallery", () => {
  it("a tile shows its cover or swatch, name, @command, category and file count; a deleted cover says so", async () => {
    mount([COLOR, LOGO, wireItem("b-gone", "gone", "Gone", { images: [image("a-9", false)] })]);
    const color = await tileOf("Brand color");
    expect(color).toHaveTextContent("@brand-color");
    expect(within(color).getByTestId("element-category-chip")).toHaveTextContent("Other");
    expect(within(color).getByTestId("element-cover-swatch")).toBeInTheDocument();
    const logo = await tileOf("Logo");
    expect(within(logo).getByTestId("element-category-chip")).toHaveTextContent("Prop");
    expect(within(logo).getByTestId("element-files-count")).toHaveTextContent("2");
    expect(logo.querySelector("img")).toHaveAttribute("src", "https://media.test/a-1.png");
    expect(within(await tileOf("Gone")).getByTestId("element-cover-gone")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New element" })).toBeInTheDocument();
  });

  it("filters by category tab; the search opens under the tabs from its icon, finds by name, command or text, Escape closes it", async () => {
    const user = userEvent.setup();
    mount([COLOR, LOGO]);
    await tileOf("Logo");
    await user.click(within(screen.getByTestId("element-categories")).getByRole("radio", { name: /Prop/ }));
    expect(screen.getAllByTestId("element-tile")).toHaveLength(1);
    await user.click(within(screen.getByTestId("element-categories")).getByRole("radio", { name: "All" }));

    expect(screen.queryByTestId("element-search")).toBeNull();
    const toggle = screen.getByTestId("element-search-toggle");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const search = screen.getByTestId("element-search");
    expect(search).toHaveFocus();
    await user.type(search, "c8553d");
    expect(screen.getAllByTestId("element-tile")).toHaveLength(1);
    await user.clear(search);
    await user.type(search, "nothing here");
    expect(screen.getByTestId("element-no-match")).toHaveTextContent(/^Nothing matches “nothing here”/);
    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("element-search")).toBeNull();
    expect(toggle).toHaveFocus();
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getAllByTestId("element-tile")).toHaveLength(2);
  });

  it("an empty search closes when the focus leaves it", async () => {
    const user = userEvent.setup();
    mount([COLOR]);
    await tileOf("Brand color");
    await user.click(screen.getByTestId("element-search-toggle"));
    expect(screen.getByTestId("element-search")).toBeInTheDocument();
    await user.tab();
    expect(screen.queryByTestId("element-search")).toBeNull();
  });

  it("says a failed load and reads it again", async () => {
    const user = userEvent.setup();
    server.use(http.get(api("/api/elements"), () => HttpResponse.json({ detail: "no" }, { status: 400 })));
    renderWith(<ElementsSettings />, { auth: { user: makeUser() } });
    await screen.findByTestId("element-failed");
    server.use(http.get(api("/api/elements"), () => HttpResponse.json({ items: [COLOR], limit: 100 })));
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await tileOf("Brand color")).toBeInTheDocument();
  });

  it("empty: two ways in and one example per category; a text example creates a text with a derived command", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    mount([], [http.post(api("/api/elements"), () => HttpResponse.json(wireItem("b-new", "summer-sale-cta", "Summer sale CTA", { text: "20% off" }), { status: 201 }))]);
    await screen.findByTestId("element-empty");
    expect(screen.getByTestId("element-create-photo")).toHaveTextContent("Create from a photo");
    expect(screen.getByTestId("element-create-text")).toHaveTextContent("New text element");
    expect(screen.getAllByTestId("element-example").map((chip) => chip.getAttribute("data-category"))).toEqual(["character", "prop", "location", "brand", "voice", "other"]);
    await user.click(screen.getByRole("button", { name: "Summer sale CTA" }));
    expect(screen.getByTestId("element-name")).toHaveValue("Summer sale CTA");
    expect(screen.getByTestId("element-slug")).toHaveValue("summer-sale-cta");
    // The text example comes with its words, so Create works at once (an empty text left Create dead).
    const sample = "Summer sale: 20% off everything until Sunday. Link in bio.";
    expect(screen.getByTestId("element-text")).toHaveValue(sample);
    // With no file it is Other: the category is locked and says why.
    expect(screen.getByTestId("element-category")).toHaveTextContent("Other");
    await user.clear(screen.getByTestId("element-text"));
    expect(screen.getByTestId("element-save")).toBeDisabled();
    expect(screen.getByTestId("element-save-reason")).toHaveTextContent("Add text or a file");
    await user.type(screen.getByTestId("element-text"), "20% off");
    await user.click(screen.getByTestId("element-save"));
    expect(await tileOf("Summer sale CTA")).toBeInTheDocument();
    const [post] = (await requests.matching("/api/elements")).filter((r) => r.method === "POST");
    expect(post.jsonBody).toEqual({ name: "Summer sale CTA", text: "20% off", category: "other", asset_ids: [] });
    expect(capture).toHaveBeenCalledWith("element_created", { category: "other", source: "settings" });
  });

  it("New on a category's tab starts on it; the category is always open and the fields ask for that kind", async () => {
    const user = userEvent.setup();
    mount([COLOR]);
    await tileOf("Brand color");
    await user.click(screen.getByRole("radio", { name: "Location" }));
    await user.click(screen.getByTestId("element-create"));
    const category = screen.getByTestId("element-category");
    expect(category).toHaveTextContent("Location");
    expect(category).not.toBeDisabled();
    expect(screen.getByTestId("element-category-hint")).toHaveTextContent("A scene your images and videos happen in");
    expect(screen.getByTestId("element-name")).toHaveAttribute("placeholder", "e.g. Our studio");
    expect(screen.getByTestId("element-files-hint")).toHaveTextContent("Photos of the scene");
    await pickCategory(user, "prop");
    expect(screen.getByTestId("element-name")).toHaveAttribute("placeholder", "e.g. Our coffee mug");
    expect(screen.getByTestId("element-text").getAttribute("placeholder")).toMatch(/^What it is and what must stay exact/);
  });

  it("the derived command steps past one taken, as the server will; a typed taken one blocks Save", async () => {
    const user = userEvent.setup();
    mount([wireItem("b-n", "notion", "Notion notes", { text: "x" })]);
    await tileOf("Notion notes");
    await user.click(screen.getByTestId("element-create"));
    await pickCategory(user, "other");
    await user.type(screen.getByTestId("element-name"), "Notion");
    expect(screen.getByTestId("element-slug")).toHaveValue("notion-2");
    expect(screen.getByTestId("element-slug-note")).toHaveTextContent("@notion is taken, so this one is @notion-2");
    await user.clear(screen.getByTestId("element-slug"));
    await user.type(screen.getByTestId("element-slug"), "notion");
    expect(screen.getByTestId("element-slug-error")).toHaveTextContent("@notion is taken by another element or a connector. Pick another.");
    await user.type(screen.getByTestId("element-text"), "x");
    expect(screen.getByTestId("element-save")).toBeDisabled();
    expect(screen.getByTestId("element-save-reason")).toHaveTextContent("Pick another command");
  });

  it("opens ?edit=<id>, reorders and removes files and saves them", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    window.history.replaceState(null, "", "/settings/elements?edit=b-logo");
    mount(
      [COLOR, wireItem("b-logo", "logo", "Logo", { images: [image("a-1"), image("a-2"), image("a-3"), image("a-4")] })],
      [http.put(api("/api/elements/:id"), () => HttpResponse.json(LOGO))],
    );
    const form = await screen.findByTestId("element-form");
    expect(window.location.search).toBe("");
    const tiles = within(form).getAllByTestId("element-image");
    expect(within(tiles[0]).getByTestId("element-image-cover")).toHaveTextContent("Cover");
    // A click on a file opens it whole, ← → through the rest; Esc goes back to the form.
    await user.click(within(tiles[1]).getByRole("button", { name: "Open file 2" }));
    const viewer = await screen.findByTestId("element-files-viewer");
    expect(within(viewer).getByTestId("media-viewer-subtitle")).toHaveTextContent("File 2 of 4");
    await user.click(within(viewer).getByTestId("media-viewer-next"));
    expect(within(viewer).getByTestId("media-viewer-subtitle")).toHaveTextContent("File 3 of 4");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByTestId("element-files-viewer")).toBeNull());
    expect(screen.getByTestId("element-form")).toBeInTheDocument();
    // Full: nothing to add until one goes.
    expect(within(form).queryByTestId("element-add-image")).toBeNull();
    await user.click(within(tiles[0]).getByRole("button", { name: "Move file 1 right" }));
    await user.click(within(within(form).getAllByTestId("element-image")[2]).getByTestId("element-image-remove"));
    expect(within(form).getByTestId("element-add-image")).toBeInTheDocument();
    await user.click(within(form).getByTestId("element-save"));
    await waitFor(() => expect(screen.queryByTestId("element-form")).toBeNull());
    const [put] = (await requests.matching("/api/elements/b-logo")).filter((r) => r.method === "PUT");
    expect(put.jsonBody).toEqual({ name: "Logo", slug: "logo", text: "", category: "prop", asset_ids: ["a-2", "a-1", "a-4"] });
  });

  it("asks before Escape drops what was typed; unchanged or put back it closes, and Cancel never asks", async () => {
    const user = userEvent.setup();
    mount([COLOR]);
    const typed = async (text: string) => {
      await menuAction(user, "Brand color", "element-edit");
      await user.type(await screen.findByTestId("element-name"), text);
      await user.keyboard("{Escape}");
    };
    const closed = () => waitFor(() => expect(screen.queryByTestId("element-form")).toBeNull());

    await typed("x{Backspace}");
    await closed();
    expect(screen.queryByTestId("discard-changes")).toBeNull();

    await typed(" two");
    const ask = await screen.findByTestId("discard-changes");
    await user.click(within(ask).getByRole("button", { name: "Keep editing" }));
    await waitFor(() => expect(screen.queryByTestId("discard-changes")).toBeNull());
    expect(screen.getByTestId("element-name")).toHaveValue("Brand color two");
    await user.keyboard("{Escape}");
    await user.click(await screen.findByTestId("discard-changes-confirm"));
    await closed();

    await menuAction(user, "Brand color", "element-edit");
    await user.type(await screen.findByTestId("element-name"), " two");
    await user.click(within(screen.getByTestId("element-form")).getByRole("button", { name: "Cancel" }));
    await closed();
    expect(screen.queryByTestId("discard-changes")).toBeNull();
  });

  it("shows an element's category with its line and saves another one", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    mount([LOGO], [http.put(api("/api/elements/:id"), () => HttpResponse.json({ ...LOGO, category: "brand" }))]);
    await user.click(within(await tileOf("Logo")).getByRole("button", { name: "Edit Logo" }));
    expect(await screen.findByTestId("element-category")).toHaveTextContent("Prop");
    await user.click(screen.getByTestId("element-category"));
    await user.click(await screen.findByTestId("element-category-brand"));
    expect(screen.getByTestId("element-category")).toHaveTextContent("Brand");
    await user.click(screen.getByTestId("element-save"));
    await waitFor(() => expect(screen.queryByTestId("element-form")).toBeNull());
    const [put] = (await requests.matching("/api/elements/b-logo")).filter((r) => r.method === "PUT");
    expect(put.jsonBody).toMatchObject({ category: "brand" });
  });

  it("leaves untouched files out of an edit, so a deleted file never blocks it", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    const gone = wireItem("b-gone", "gone", "Gone", { text: "x", images: [image("a-1", false)] });
    mount([gone], [http.put(api("/api/elements/:id"), () => HttpResponse.json({ ...gone, text: "xy" }))]);
    await user.click(within(await tileOf("Gone")).getByRole("button", { name: "Edit Gone" }));
    await user.type(await screen.findByTestId("element-text"), "y");
    await user.click(screen.getByTestId("element-save"));
    await waitFor(() => expect(screen.queryByTestId("element-form")).toBeNull());
    const [put] = (await requests.matching("/api/elements/b-gone")).filter((r) => r.method === "PUT");
    expect(put.jsonBody).toEqual({ name: "Gone", slug: "gone", text: "xy", category: "prop" });
  });

  it.each([
    ["element_slug_taken", 409, "Another element already has this command"],
    ["element_limit_reached", 409, "You have as many elements as you can keep. Delete one to add another."],
    ["element_empty", 422, "Add text or a file"],
    ["element_not_found", 404, "This element was deleted. Close the form to see your elements."],
  ])("says %s in the form", async (code, status, words) => {
    const user = userEvent.setup();
    mount([COLOR], [refuse("post", "/api/elements", status, code)]);
    await tileOf("Brand color");
    await user.click(screen.getByTestId("element-create"));
    await pickCategory(user, "other");
    await user.type(screen.getByTestId("element-name"), "Mine");
    await user.type(screen.getByTestId("element-text"), "x");
    await user.click(screen.getByTestId("element-save"));
    expect((await screen.findAllByText(words)).length).toBeGreaterThan(0);
    if (code === "element_slug_taken") expect(screen.getByTestId("element-slug")).toHaveAttribute("aria-invalid", "true");
    if (code === "element_empty") expect(screen.getByTestId("element-text")).toHaveAttribute("aria-invalid", "true");
    expect(screen.queryByText(/Couldn’t create the element/)).toBeNull();
  });

  it("duplicates with the files still in Media, and deletes after the confirm", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    // The server's list follows the copy and the delete: a change refetches the list 200 ms on, and a fixed list took
    // the copy's tile away under the delete menu on a slow runner (public CI of 1.0.0).
    const stored = [wireItem("b-logo", "logo", "Logo", { images: [image("a-1"), image("a-2", false)] })];
    mount(stored, [
      http.post(api("/api/elements"), () => {
        const copy = wireItem("b-copy", "logo-copy", "Logo Copy", { images: [image("a-1")] });
        stored.push(copy);
        return HttpResponse.json(copy, { status: 201 });
      }),
      http.delete(api("/api/elements/:id"), ({ params }) => {
        stored.splice(stored.findIndex((item) => item.id === params.id), 1);
        return new HttpResponse(null, { status: 204 });
      }),
    ]);
    await menuAction(user, "Logo", "element-duplicate");
    await tileOf("Logo Copy");
    const [post] = (await requests.matching("/api/elements")).filter((r) => r.method === "POST");
    expect(post.jsonBody).toEqual({ name: "Logo Copy", text: "", category: "prop", asset_ids: ["a-1"] });
    await menuAction(user, "Logo Copy", "element-delete");
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("“Logo Copy” and its @logo-copy command will be deleted. Its files stay in Media.");
    await user.click(screen.getByTestId("element-confirm-delete"));
    await waitFor(() => expect(screen.getAllByTestId("element-tile")).toHaveLength(1));
    expect((await requests.matching("/api/elements/b-copy")).some((r) => r.method === "DELETE")).toBe(true);
  });

  it("keeps a command starting with a letter, saying why a digit went", async () => {
    const user = userEvent.setup();
    mount([COLOR]);
    await tileOf("Brand color");
    await user.click(screen.getByTestId("element-create"));
    await pickCategory(user, "other");
    await user.type(screen.getByTestId("element-slug"), "5");
    expect(screen.getByTestId("element-slug")).toHaveValue("");
    expect(screen.getByText("A command starts with a letter")).toBeInTheDocument();
    await user.type(screen.getByTestId("element-slug"), "logo");
    expect(screen.getByTestId("element-slug")).toHaveValue("logo");
    expect(screen.queryByText("A command starts with a letter")).toBeNull();
  });
});

describe("a voice element", () => {
  const sample = (id: string, extra: Record<string, unknown> = {}) => ({
    ...image(id), url: `https://media.test/${id}.mp3`, width: null, height: null, media_type: "audio", duration_seconds: 6, file_name: "maya.mp3", ...extra,
  });
  const VOICE = wireItem("b-voice", "maya-voice", "Maya voice", { category: "voice", text: "Warm, low, slight Irish accent", images: [sample("s-1")] });

  it("its tile shows the voice glyph and plays its sample; the form plays it and saves a text edit as it is", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    mount([VOICE, LOGO], [http.put(api("/api/elements/:id"), () => HttpResponse.json({ ...VOICE, text: "Warm, low, slight Irish accent, slow" }))]);
    const tile = await tileOf("Maya voice");
    expect(within(tile).getByTestId("element-category-chip")).toHaveTextContent("Voice");
    expect(within(tile).getByTestId("element-cover-voice")).toHaveTextContent("maya.mp3");
    expect(tile.querySelector("img")).toBeNull();
    expect(within(tile).getByRole("button", { name: "Play maya.mp3" })).toBeInTheDocument();
    await user.click(within(screen.getByTestId("element-categories")).getByRole("radio", { name: /Voice/ }));
    expect(screen.getAllByTestId("element-tile")).toHaveLength(1);
    await user.click(within(tile).getByRole("button", { name: "Edit Maya voice" }));
    const form = await screen.findByTestId("element-form");
    expect(within(form).queryByTestId("element-images")).toBeNull();
    const row = within(form).getByTestId("element-voice-file");
    expect(within(row).getByRole("button", { name: "Play maya.mp3" })).toBeInTheDocument();
    expect(within(row).getByTestId("audio-duration")).toHaveTextContent(/^0:06$/);
    // One sample: nothing to add until it goes.
    expect(within(form).queryByTestId("element-add-voice")).toBeNull();
    await user.type(within(form).getByTestId("element-text"), ", slow");
    await user.click(within(form).getByTestId("element-save"));
    await waitFor(() => expect(screen.queryByTestId("element-form")).toBeNull());
    const [put] = (await requests.matching("/api/elements/b-voice")).filter((r) => r.method === "PUT");
    expect(put.jsonBody).toEqual({ name: "Maya voice", slug: "maya-voice", text: "Warm, low, slight Irish accent, slow", category: "voice" });
  });

  it("switching to or from Voice with files it can't keep says why and holds Save until they go", async () => {
    const user = userEvent.setup();
    mount([VOICE, LOGO]);
    await user.click(within(await tileOf("Maya voice")).getByRole("button", { name: "Edit Maya voice" }));
    await pickCategory(user, "character");
    const audioOnly = "Only a voice keeps audio. Remove the sample, or make it Voice.";
    expect(screen.getByRole("alert")).toHaveTextContent(audioOnly);
    expect(screen.getByTestId("element-save")).toBeDisabled();
    expect(screen.getByTestId("element-save-reason")).toHaveTextContent(audioOnly);
    // The photos field shows the sample as a sound mark with its ×, never a picture.
    expect(within(screen.getByTestId("element-images")).getByTestId("element-audio-mark")).toBeInTheDocument();
    await user.click(screen.getByTestId("element-image-remove"));
    expect(screen.queryByText(audioOnly)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    await user.click(within(await tileOf("Logo")).getByRole("button", { name: "Edit Logo" }));
    await pickCategory(user, "voice");
    const noPhotos = "A voice keeps one audio sample, no photos or videos. Remove them, or pick another category.";
    expect(screen.getByTestId("element-save-reason")).toHaveTextContent(noPhotos);
    expect(screen.getByTestId("element-files-hint")).toHaveTextContent("One clean sample of the voice alone");
    for (const remove of screen.getAllByTestId("element-voice-remove")) await user.click(remove);
    expect(screen.queryByText(noPhotos)).toBeNull();
    expect(screen.getByTestId("element-add-voice")).toHaveTextContent("Add voice sample");
  });

  it.each([
    ["element_voice_sample", "A voice keeps one audio sample: an MP3 or WAV of 2–15 seconds."],
    ["element_audio_not_allowed", "Only a voice keeps audio. Remove the sample, or make it Voice."],
  ])("says %s in the form", async (code, words) => {
    const user = userEvent.setup();
    mount([VOICE], [refuse("put", "/api/elements/:id", 422, code)]);
    await user.click(within(await tileOf("Maya voice")).getByRole("button", { name: "Edit Maya voice" }));
    await user.type(await screen.findByTestId("element-text"), "!");
    await user.click(screen.getByTestId("element-save"));
    expect(await screen.findByText(words)).toBeInTheDocument();
    expect(screen.queryByText(/Couldn’t save the element/)).toBeNull();
  });
});

describe("an element named in a skill", () => {
  const skill = (id: string, name: string, instructions: string) => ({
    id, slug: id, name, kind: "image", description: "", instructions,
    always: false, is_default: false, enabled: true, order: 0, last_used_at: null,
    created_at: "2026-11-22T08:00:00Z", updated_at: "2026-11-22T08:00:00Z",
  });

  it("its delete names the skills; a rename warns nothing and says how many skills the server updated", async () => {
    const user = userEvent.setup();
    mount([COLOR, LOGO], [
      http.get(api("/api/skills"), () => HttpResponse.json({
        skills: [skill("launch", "Launch", "Start with @logo."), skill("card", "Quote card", "Put (@logo) in a corner")], limit: 50,
      })),
      http.put(api("/api/elements/:id"), () => HttpResponse.json({ ...LOGO, slug: "logo-new", skills_rewritten: 2 })),
    ]);
    await menuAction(user, "Logo", "element-delete");
    expect(await screen.findByTestId("element-delete-used")).toHaveTextContent(/^Used in Launch and Quote card\./);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(within(await tileOf("Logo")).getByRole("button", { name: "Edit Logo" }));
    await user.type(await screen.findByTestId("element-slug"), "-new");
    expect(screen.queryByTestId("element-rename-used")).toBeNull();
    await user.click(screen.getByTestId("element-save"));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Updated @logo to @logo-new in 2 skills"));
  });
});

describe("links between elements", () => {
  const link = (item: WireItem) => ({ id: item.id, slug: item.slug, name: item.name });
  const MIA = wireItem("c-mia", "mia", "Mia", { category: "character", text: "Our mascot", voice: null, locations: [], props: [], characters: [] });
  const MAYA = wireItem("v-maya", "maya-voice", "Maya voice", { category: "voice", text: "Warm", voice: null, locations: [], props: [], characters: [] });
  const STUDIO = wireItem("l-studio", "studio", "The studio", { category: "location", text: "White walls", voice: null, locations: [], props: [], characters: [] });

  it("a character picks its voice and a place; the PUT sends them, and the tiles say who each belongs to", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    const linked = { ...MIA, voice: link(MAYA), locations: [link(STUDIO)] };
    let saved = false;
    mount([MIA, MAYA, STUDIO], [
      http.put(api("/api/elements/:id"), () => { saved = true; return HttpResponse.json(linked); }),
    ]);
    // After the save every list reads again: the voice and the place now name Mia.
    server.use(http.get(api("/api/elements"), () => HttpResponse.json({
      items: saved ? [linked, { ...MAYA, characters: [link(MIA)] }, { ...STUDIO, characters: [link(MIA)] }] : [MIA, MAYA, STUDIO], limit: 100,
    })));
    await user.click(within(await tileOf("Mia")).getByRole("button", { name: "Edit Mia" }));
    expect(screen.queryByTestId("element-characters-field")).toBeNull();
    await user.click(await screen.findByTestId("element-voice"));
    await user.click(await screen.findByTestId("element-voice-option-maya-voice"));
    expect(screen.getByTestId("element-voice")).toHaveTextContent("Maya voice@maya-voice");
    const place = within(screen.getByTestId("element-locations")).getByRole("checkbox", { name: /The studio/ });
    await user.click(place);
    expect(place).toHaveAttribute("aria-checked", "true");
    await user.click(screen.getByTestId("element-save"));
    await waitFor(() => expect(screen.queryByTestId("element-form")).toBeNull());
    const [put] = (await requests.matching("/api/elements/c-mia")).filter((r) => r.method === "PUT");
    expect(put.jsonBody).toEqual({ name: "Mia", slug: "mia", text: "Our mascot", category: "character", voice: "v-maya", locations: ["l-studio"] });
    await waitFor(() => expect(within(screen.getAllByTestId("element-tile").find((t) => within(t).queryByText("The studio"))!).getByTestId("element-tile-links")).toHaveTextContent(/^Mia$/));
    expect(within(await tileOf("Mia")).getByTestId("element-tile-links")).toHaveTextContent(/^Maya voice1 place$/);
  });

  it("a location picks its characters; an unchanged link is left out, and a character with no voices saved says so", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    mount([MIA, STUDIO], [http.put(api("/api/elements/:id"), () => HttpResponse.json({ ...STUDIO, characters: [link(MIA)] }))]);
    await user.click(within(await tileOf("The studio")).getByRole("button", { name: "Edit The studio" }));
    expect(screen.getByTestId("element-characters-field")).toHaveTextContent("The characters this place belongs to");
    await user.click(within(screen.getByTestId("element-characters")).getByRole("checkbox", { name: /Mia/ }));
    await user.click(screen.getByTestId("element-save"));
    await waitFor(() => expect(screen.queryByTestId("element-form")).toBeNull());
    const [put] = (await requests.matching("/api/elements/l-studio")).filter((r) => r.method === "PUT");
    expect(put.jsonBody).toMatchObject({ category: "location", characters: ["c-mia"] });
    expect(put.jsonBody).not.toHaveProperty("voice");

    await user.click(within(await tileOf("Mia")).getByRole("button", { name: "Edit Mia" }));
    expect(await screen.findByTestId("element-voice-none")).toHaveTextContent(/^No voices yet$/);
    // Switched to a prop: no links shown, none sent.
    await pickCategory(user, "prop");
    expect(screen.queryByTestId("element-locations-field")).toBeNull();
  });

  it("a character picks its props and a prop its characters; the tiles say so", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    const COAT = wireItem("p-coat", "red-coat", "Red coat", { category: "prop", text: "Red wool", voice: null, locations: [], props: [], characters: [] });
    const linked = { ...MIA, props: [link(COAT)] };
    let saved = false;
    mount([MIA, COAT], [http.put(api("/api/elements/:id"), () => { saved = true; return HttpResponse.json(linked); })]);
    server.use(http.get(api("/api/elements"), () => HttpResponse.json({
      items: saved ? [linked, { ...COAT, characters: [link(MIA)] }] : [MIA, COAT], limit: 100,
    })));
    await user.click(within(await tileOf("Mia")).getByRole("button", { name: "Edit Mia" }));
    await user.click(within(await screen.findByTestId("element-props")).getByRole("checkbox", { name: /Red coat/ }));
    await user.click(screen.getByTestId("element-save"));
    await waitFor(() => expect(screen.queryByTestId("element-form")).toBeNull());
    const [put] = (await requests.matching("/api/elements/c-mia")).filter((r) => r.method === "PUT");
    expect(put.jsonBody).toEqual({ name: "Mia", slug: "mia", text: "Our mascot", category: "character", props: ["p-coat"] });
    await waitFor(async () => expect(within(await tileOf("Mia")).getByTestId("element-tile-links")).toHaveTextContent(/^1 prop$/));
    await waitFor(async () => expect(within(await tileOf("Red coat")).getByTestId("element-tile-links")).toHaveTextContent(/^Mia$/));

    await user.click(within(await tileOf("Red coat")).getByRole("button", { name: "Edit Red coat" }));
    expect(await screen.findByTestId("element-characters-field")).toHaveTextContent("The characters this belongs to");
    expect(within(screen.getByTestId("element-characters")).getByRole("checkbox", { name: /Mia/ })).toHaveAttribute("aria-checked", "true");
  });

  it("says a refused link at its field", async () => {
    const user = userEvent.setup();
    mount([MIA, STUDIO], [http.put(api("/api/elements/:id"), () => HttpResponse.json(
      { detail: "No.", code: "element_link_invalid", field: "locations", ref: "l-studio" }, { status: 422 },
    ))]);
    await user.click(within(await tileOf("Mia")).getByRole("button", { name: "Edit Mia" }));
    await user.click(within(await screen.findByTestId("element-locations")).getByRole("checkbox", { name: /The studio/ }));
    await user.click(screen.getByTestId("element-save"));
    expect(await screen.findByText("@studio can’t be linked here. Remove it and save again.")).toBeInTheDocument();
  });
});
