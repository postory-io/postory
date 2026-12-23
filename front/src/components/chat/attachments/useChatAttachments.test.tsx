/** The composer's photo queue: checks before upload, progress, remove, retry, send and restore. */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/locales/en.json";
import { ApiError } from "@/services/api";
import { chatPhotoFromLibrary, deleteChatPhoto, uploadChatPhoto, type ConfirmedChatPhoto } from "@/services/chatAttachments";
import type { MediaAsset } from "@/services/mediaLibrary";
import { jpegFile, makeFile, pdfFile, pngFile } from "@/test/fakes/files";
import { IntlWrapper } from "@/test/render";
import { deferred } from "@/test/support/deferred";

import { turnPhotoFields } from "@/hooks/chat/turnActivity";

import { photoRefusalMessage } from "./chatPhotoRefusal";
import { useChatAttachments } from "./useChatAttachments";

vi.mock("@/services/chatAttachments", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/chatAttachments")>()),
  uploadChatPhoto: vi.fn(),
  deleteChatPhoto: vi.fn(),
  chatPhotoFromLibrary: vi.fn(),
}));
vi.mock("@/lib/imageProcessing", () => ({ processImage: vi.fn(async (file: File) => file) }));

const confirmed = (id: string): ConfirmedChatPhoto => ({
  id, url: `https://cdn.test/u/chat/${id}.jpg`, mime_type: "image/jpeg", file_size: 1000, width: 800, height: 600,
});

let urls = 0;
beforeEach(() => {
  urls = 0;
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => `blob:local-${++urls}`) });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
  vi.mocked(uploadChatPhoto).mockReset();
  vi.mocked(deleteChatPhoto).mockReset().mockResolvedValue(undefined);
});
afterEach(() => {
  Reflect.deleteProperty(URL, "createObjectURL");
  Reflect.deleteProperty(URL, "revokeObjectURL");
});

function mount(enabled = true) {
  return renderHook(() => useChatAttachments({ enabled }), { wrapper: IntlWrapper });
}

describe("useChatAttachments", () => {
  it("distinguishes an example from the user’s own file with the same name after upload", async () => {
    vi.mocked(uploadChatPhoto).mockResolvedValueOnce(confirmed("own")).mockResolvedValueOnce(confirmed("sample"));
    const { result } = mount();
    await act(async () => { result.current.addFiles([jpegFile(1000, "me.jpg")]); });
    await act(async () => { result.current.addFiles([jpegFile(1000, "me.jpg")], { fromExample: true }); });
    expect(result.current.items.map((item) => [item.photo?.id, !!item.fromExample])).toEqual([["own", false], ["sample", true]]);
  });

  it("puts another picture in a tile's place, the unsent copy of the first deleted", async () => {
    vi.mocked(uploadChatPhoto).mockResolvedValueOnce(confirmed("bare")).mockResolvedValueOnce(confirmed("other"));
    vi.mocked(chatPhotoFromLibrary).mockResolvedValueOnce(confirmed("framed"));
    const { result } = mount();
    await act(async () => { result.current.addFiles([jpegFile(1000, "a.jpg"), jpegFile(1000, "b.jpg")]); });
    const { key } = result.current.items[0];
    await act(async () => { result.current.putPicture(key, { id: "asset", file_name: "framed.jpg", url: "https://cdn.test/asset.jpg" }); });
    expect(chatPhotoFromLibrary).toHaveBeenCalledWith("asset");
    expect(deleteChatPhoto).toHaveBeenCalledWith("bare");
    expect(result.current.items.map((item) => [item.status, item.photo?.id])).toEqual([["ready", "framed"], ["ready", "other"]]);
    expect(result.current.items[0].key).toBe(key);
  });

  it("uploads with progress, blocks send while uploading, then hands the photos to a send", async () => {
    const upload = deferred<ConfirmedChatPhoto>();
    let progress: ((p: number) => void) | undefined;
    vi.mocked(uploadChatPhoto).mockImplementation((_file, onProgress) => { progress = onProgress; return upload.promise; });
    const { result } = mount();

    act(() => result.current.addFiles([jpegFile()]));
    expect(result.current.items).toHaveLength(1);
    expect(result.current.items[0]).toMatchObject({ status: "uploading", previewUrl: "blob:local-1" });
    expect(result.current.isUploading).toBe(true);
    expect(result.current.hasPhotos).toBe(false);

    await act(async () => { await Promise.resolve(); });
    act(() => progress?.(40));
    expect(result.current.items[0].progress).toBe(40);

    await act(async () => { upload.resolve(confirmed("p1")); });
    expect(result.current.isUploading).toBe(false);
    expect(result.current.hasPhotos).toBe(true);

    let sent: ReturnType<typeof result.current.takeForSend> = [];
    act(() => { sent = result.current.takeForSend(); });
    expect(sent).toEqual([{ id: "p1", url: "https://cdn.test/u/chat/p1.jpg", width: 800, height: 600 }]);
    expect(result.current.items).toEqual([]);
    expect(deleteChatPhoto).not.toHaveBeenCalled();
  });

  it("refuses HEIC, PDF and a file over 8 MB in the strip and keeps the rest", async () => {
    vi.mocked(uploadChatPhoto).mockImplementation(async () => confirmed("ok"));
    const { result } = mount();

    await act(async () => {
      result.current.addFiles([
        makeFile("IMG_1.HEIC", { type: "" }), pdfFile(), pngFile(9 * 1024 * 1024, "huge.png"), jpegFile(),
      ]);
    });

    const byName = Object.fromEntries(result.current.items.map((i) => [i.name, i]));
    expect(byName["IMG_1.HEIC"]).toMatchObject({ status: "error", retryable: false, error: en["chat.attach.error_heic"] });
    expect(byName["doc.pdf"]).toMatchObject({ status: "error", error: en["chat.attach.error_type"] });
    expect(byName["huge.png"]).toMatchObject({ status: "error", error: en["chat.attach.error_too_large"] });
    expect(byName["photo.jpg"]).toMatchObject({ status: "ready" });
    // Only the photo that passed went up; a refused one never reached the server.
    expect(uploadChatPhoto).toHaveBeenCalledTimes(1);
  });

  it("takes at most 10 photos a message and says so", async () => {
    vi.mocked(uploadChatPhoto).mockImplementation(async () => confirmed("p"));
    const { result } = mount();
    await act(async () => { result.current.addFiles(Array.from({ length: 11 }, (_, i) => jpegFile(1000, `p${i}.jpg`))); });
    expect(result.current.items).toHaveLength(10);
    expect(result.current.notice).toBe("At most 10 files per message — the rest were not added.");
  });

  it("removes a photo and deletes its file; one removed mid-upload is deleted once confirmed", async () => {
    const slow = deferred<ConfirmedChatPhoto>();
    vi.mocked(uploadChatPhoto).mockResolvedValueOnce(confirmed("done")).mockReturnValueOnce(slow.promise);
    const { result } = mount();
    await act(async () => { result.current.addFiles([jpegFile(1000, "a.jpg")]); });
    await act(async () => { result.current.addFiles([jpegFile(1000, "b.jpg")]); });

    act(() => result.current.remove(result.current.items[0].key));
    expect(deleteChatPhoto).toHaveBeenCalledWith("done");
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:local-1");

    act(() => result.current.remove(result.current.items[0].key));
    expect(result.current.items).toEqual([]);
    await act(async () => { slow.resolve(confirmed("late")); });
    expect(deleteChatPhoto).toHaveBeenCalledWith("late");
    expect(result.current.items).toEqual([]);
  });

  it("offers Retry after a network failure but not after a refusal of the file", async () => {
    vi.mocked(uploadChatPhoto)
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new ApiError(422, { detail: "x", code: "chat_photo_unreadable" }))
      .mockResolvedValueOnce(confirmed("again"));
    const { result } = mount();
    await act(async () => { result.current.addFiles([jpegFile(1000, "net.jpg"), jpegFile(1000, "bad.jpg")]); });

    const [net, bad] = result.current.items;
    expect(net).toMatchObject({ status: "error", retryable: true, error: en["chat.attach.error_upload"] });
    expect(bad).toMatchObject({ status: "error", retryable: false, error: en["chat.attach.error_unreadable"] });

    await act(async () => { result.current.retry(bad.key); });
    expect(uploadChatPhoto).toHaveBeenCalledTimes(2);
    await act(async () => { result.current.retry(net.key); });
    expect(result.current.items[0]).toMatchObject({ status: "ready", photo: { id: "again" } });
  });

  it("puts a failed send's photos back at the start of the strip", () => {
    const { result } = mount();
    act(() => result.current.restore([{ id: "p9", url: "https://cdn.test/p9.jpg" }]));
    expect(result.current.items[0]).toMatchObject({ status: "ready", previewUrl: "https://cdn.test/p9.jpg", photo: { id: "p9" } });
    expect(result.current.hasPhotos).toBe(true);
  });

  it("a send with no ready photo still clears the failed tiles", async () => {
    vi.mocked(uploadChatPhoto).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    const { result } = mount();
    await act(async () => { result.current.addFiles([jpegFile()]); });
    expect(result.current.items[0].status).toBe("error");
    let sent: ReturnType<typeof result.current.takeForSend> = [{ id: "x", url: null }];
    act(() => { sent = result.current.takeForSend(); });
    expect(sent).toEqual([]);
    expect(result.current.items).toEqual([]);
  });

  it("adds nothing when photos are off", () => {
    const { result } = mount(false);
    act(() => result.current.addFiles([jpegFile()]));
    expect(result.current.items).toEqual([]);
    expect(uploadChatPhoto).not.toHaveBeenCalled();
  });

  it("words every server refusal from the catalogue", () => {
    const fm = ({ defaultMessage }: { defaultMessage?: unknown }) => String(defaultMessage);
    for (const code of [
      "chat_photo_type", "chat_photo_too_large", "chat_photo_too_many_pixels", "chat_photo_too_many_frames",
      "chat_photo_timeout", "chat_photo_unreadable", "upload_bytes_daily_limit", "anything_else",
      "chat_document_type", "chat_document_too_large", "chat_document_too_many_pages", "chat_document_too_long",
      "chat_document_no_text", "chat_document_unreadable",
    ]) {
      const text = photoRefusalMessage(new ApiError(422, { detail: "d", code }), fm as never);
      expect(Object.values(en)).toContain(text);
    }
    expect(photoRefusalMessage(new ApiError(413, { detail: "File too large" }), fm as never)).toBe("This file is too large.");
  });

  it("copies library picks into the strip up to the places left, retries a failed copy", async () => {
    const libraryAsset = (id: string) => ({ id, url: `https://cdn.test/lib/${id}.jpg`, file_name: `${id}.jpg` }) as MediaAsset;
    vi.mocked(chatPhotoFromLibrary).mockReset()
      .mockResolvedValueOnce(confirmed("c1"))
      .mockRejectedValueOnce(new ApiError(503, "busy"))
      .mockResolvedValueOnce(confirmed("c2"));
    const { result } = mount();
    expect(result.current.room).toBe(10);

    await act(async () => { result.current.addFromLibrary([libraryAsset("a1"), libraryAsset("a2")]); });
    expect(vi.mocked(chatPhotoFromLibrary).mock.calls.map((c) => c[0])).toEqual(["a1", "a2"]);
    expect(result.current.items.map((i) => [i.status, i.previewUrl])).toEqual([
      ["ready", "https://cdn.test/lib/a1.jpg"], ["error", "https://cdn.test/lib/a2.jpg"],
    ]);
    expect(result.current.room).toBe(9);
    expect(result.current.items[1].error).toBe(en["chat.attach.error_attach"]);
    await act(async () => { result.current.retry(result.current.items[1].key); });
    expect(vi.mocked(chatPhotoFromLibrary).mock.calls.at(-1)?.[0]).toBe("a2");
    let sent: { id: string }[] = [];
    act(() => { sent = result.current.takeForSend(); });
    expect(sent.map((p) => p.id)).toEqual(["c1", "c2"]);

    vi.mocked(chatPhotoFromLibrary).mockResolvedValue(confirmed("cx"));
    await act(async () => { result.current.addFromLibrary(Array.from({ length: 12 }, (_, i) => libraryAsset(`b${i}`))); });
    expect(result.current.items).toHaveLength(10);
    expect(result.current.notice).toBe("At most 10 files per message — the rest were not added.");
    expect(result.current.room).toBe(0);
  });

  it("shows a library pick at once from its own URL as linking (no upload), Send waiting till it is linked", async () => {
    let link: (photo: ReturnType<typeof confirmed>) => void = () => {};
    vi.mocked(chatPhotoFromLibrary).mockReset().mockImplementationOnce(() => new Promise((resolve) => { link = resolve; }));
    const { result } = mount();
    act(() => { result.current.addFromLibrary([{ id: "v1", url: "https://cdn.test/lib/v1.mp4", file_name: "v1.mp4", media_type: "video", duration_seconds: 12 }]); });
    expect(result.current.items[0]).toMatchObject({ status: "uploading", linking: true, video: true, durationSeconds: 12, previewUrl: "https://cdn.test/lib/v1.mp4" });
    expect(result.current.isUploading).toBe(true);
    await act(async () => { link(confirmed("c1")); });
    expect(result.current.items[0]).toMatchObject({ status: "ready" });
    expect(result.current.items[0].linking).toBeUndefined();
  });
});

it("uses the gallery uploader for a device video and sends its confirmed chat reference", async () => {
  const gallery = await import("@/services/mediaLibrary");
  const upload = vi.spyOn(gallery, "uploadLibraryFile").mockResolvedValue({id: "gallery-film"} as MediaAsset);
  vi.mocked(chatPhotoFromLibrary).mockResolvedValue({...confirmed("chat-film"), mime_type: "video/mp4"});
  const {result} = renderHook(() => useChatAttachments({enabled: true, videos: true}), {wrapper: IntlWrapper});
  const film = new File(["video"], "film.mp4", {type: "video/mp4"});
  await act(async () => { result.current.addFiles([film]); });
  expect(upload).toHaveBeenCalledWith(film, expect.any(Function), null, expect.any(AbortSignal), false, "chat");
  expect(chatPhotoFromLibrary).toHaveBeenCalledWith("gallery-film");
  expect(uploadChatPhoto).not.toHaveBeenCalled();
  let sent;
  act(() => { sent = result.current.takeForSend(); });
  expect(sent).toEqual([expect.objectContaining({id: "chat-film", video: true})]);
  upload.mockRestore();
});

describe("useChatAttachments — documents", () => {
  const DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  const confirmedDocument = (id: string, mime: string, name: string, pages: number | null = null): ConfirmedChatPhoto => ({
    id, url: "", mime_type: mime, file_size: 2000, name, pages, chars: 1200,
  });
  const mountChat = () => renderHook(() => useChatAttachments({ enabled: true, videos: true, documents: true }), { wrapper: IntlWrapper });

  it("uploads a document as it is, its type from the extension when the browser gave none, and sends it as document_ids", async () => {
    vi.mocked(uploadChatPhoto).mockImplementation(async (file) => (
      file.name === "notes.md" ? confirmedDocument("d-md", file.type, "notes.md") : confirmedDocument("d-pdf", file.type, "brief.pdf", 12)
    ));
    const { result } = mountChat();

    await act(async () => {
      result.current.addFiles([makeFile("notes.md", { type: "" }), makeFile("brief.pdf", { type: "application/pdf" })]);
    });

    const [mdFile] = vi.mocked(uploadChatPhoto).mock.calls[0];
    expect(mdFile.type).toBe("text/markdown");
    expect(vi.mocked(uploadChatPhoto).mock.calls[1][0].type).toBe("application/pdf");
    expect(result.current.items.map((item) => [item.name, item.document, item.status, item.previewUrl])).toEqual([
      ["notes.md", true, "ready", null], ["brief.pdf", true, "ready", null],
    ]);
    // Documents alone are a message, never photos (no image pricing, no photo tile).
    expect(result.current.hasDocuments).toBe(true);
    expect(result.current.hasPhotos).toBe(false);
    expect(URL.createObjectURL).not.toHaveBeenCalled();

    let sent: ReturnType<typeof result.current.takeForSend> = [];
    act(() => { sent = result.current.takeForSend(); });
    expect(sent.map((photo) => photo.document)).toEqual([
      { name: "notes.md", pages: null, chars: 1200 }, { name: "brief.pdf", pages: 12, chars: 1200 },
    ]);
    expect(turnPhotoFields({ content: "", clientTurnId: "t1" }, sent)).toEqual({ documentIds: ["d-md", "d-pdf"], clientTurnId: "t1" });
  });

  it("splits a message's photos and documents: photos in attachmentIds, documents in documentIds only", async () => {
    vi.mocked(uploadChatPhoto).mockImplementation(async (file) => (
      file.type === "image/jpeg" ? confirmed("p1") : confirmedDocument("d1", DOCX, "plan.docx")
    ));
    const { result } = mountChat();
    await act(async () => { result.current.addFiles([jpegFile(), makeFile("plan.docx", { type: "" })]); });
    expect(vi.mocked(uploadChatPhoto).mock.calls.map(([file]) => [file.name, file.type])).toEqual(expect.arrayContaining([["plan.docx", DOCX], ["photo.jpg", "image/jpeg"]]));

    let sent: ReturnType<typeof result.current.takeForSend> = [];
    act(() => { sent = result.current.takeForSend(); });
    expect(turnPhotoFields({ content: "read this" }, sent)).toEqual({ attachmentIds: ["p1"], documentIds: ["d1"] });
  });

  it("refuses an 11 MB PDF before any upload, and says what the server refused", async () => {
    vi.mocked(uploadChatPhoto).mockRejectedValueOnce(new ApiError(422, { detail: "x", code: "chat_document_no_text" }));
    const { result } = mountChat();

    await act(async () => {
      result.current.addFiles([makeFile("huge.pdf", { type: "application/pdf", size: 11 * 1024 * 1024 }), makeFile("scan.pdf", { type: "application/pdf" })]);
    });

    const byName = Object.fromEntries(result.current.items.map((i) => [i.name, i]));
    expect(byName["huge.pdf"]).toMatchObject({ document: true, status: "error", retryable: false, error: en["chat.attach.error_document_too_large"] });
    expect(byName["scan.pdf"]).toMatchObject({ document: true, status: "error", retryable: false, error: en["chat.attach.error_document_no_text"] });
    expect(uploadChatPhoto).toHaveBeenCalledTimes(1);
    expect(vi.mocked(uploadChatPhoto).mock.calls[0][0].name).toBe("scan.pdf");
  });

  it("takes at most 5 documents a message and says so", async () => {
    vi.mocked(uploadChatPhoto).mockImplementation(async (file) => confirmedDocument(file.name, "text/plain", file.name));
    const { result } = mountChat();
    await act(async () => { result.current.addFiles(Array.from({ length: 6 }, (_, i) => makeFile(`n${i}.txt`, { type: "text/plain" }))); });
    expect(result.current.items).toHaveLength(5);
    expect(result.current.notice).toBe("At most 5 documents per message — the rest were not added.");
  });

  it("refuses a document where documents are off (an AI image or video form)", async () => {
    const { result } = mount();
    await act(async () => { result.current.addFiles([makeFile("brief.pdf", { type: "application/pdf" })]); });
    expect(result.current.items[0]).toMatchObject({ status: "error", error: en["chat.attach.error_type"] });
    expect(result.current.items[0].document).toBeUndefined();
    expect(uploadChatPhoto).not.toHaveBeenCalled();
  });

  it("puts a failed send's documents back as document tiles", () => {
    const { result } = mountChat();
    act(() => result.current.restore([{ id: "d1", url: null, document: { name: "brief.pdf", pages: 3, chars: 900 } }]));
    expect(result.current.items[0]).toMatchObject({ name: "brief.pdf", document: true, status: "ready", kept: false });
    expect(result.current.hasDocuments).toBe(true);
  });
});
