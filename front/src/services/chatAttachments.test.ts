/** Chat photos over the wire: presign → XHR PUT → confirm, the release of a failed one, and the bubble's transform. */
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "./api";
import { transformChatPhotos, uploadChatPhoto } from "./chatAttachments";

import { jpegFile } from "@/test/fakes/files";
import { installFakeXhr } from "@/test/fakes/xhr";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

vi.setConfig({ testTimeout: 20_000 });

const ID = "c4a7f000-0000-4000-8000-000000000001";
let xhr: ReturnType<typeof installFakeXhr> | null = null;
afterEach(() => { xhr?.restore(); xhr = null; });

function serve(confirm: () => Response = () => HttpResponse.json({
  id: ID, url: "https://cdn.test/u/chat/c.jpg", mime_type: "image/jpeg", file_size: 900, width: 10, height: 20,
})) {
  const requests = captureRequests();
  server.use(
    http.post(api("/api/chat-attachments/upload"), () => HttpResponse.json({ attachment_id: ID, upload_url: "https://minio.test/in/abc" })),
    http.post(api(`/api/chat-attachments/${ID}/confirm`), confirm),
    http.delete(api(`/api/chat-attachments/${ID}`), () => new HttpResponse(null, { status: 204 })),
  );
  return requests;
}

describe("uploadChatPhoto", () => {
  it("presigns with the file's name, type and size, PUTs it with its type and confirms", async () => {
    const requests = serve();
    xhr = installFakeXhr();
    const progress = vi.fn();

    const pending = uploadChatPhoto(jpegFile(1200, "sunrise.jpg"), progress);
    await vi.waitFor(() => expect(xhr!.requests).toHaveLength(1));
    xhr.last().emitProgress(600, 1200);
    xhr.last().succeed(200);

    await expect(pending).resolves.toMatchObject({ id: ID, url: "https://cdn.test/u/chat/c.jpg" });
    expect(progress).toHaveBeenCalledWith(50);
    expect(xhr.last()).toMatchObject({ method: "PUT", url: "https://minio.test/in/abc", headers: { "Content-Type": "image/jpeg" } });
    const seen = await requests.matching("/chat-attachments");
    expect(seen.map((r) => `${r.method} ${r.path}`)).toEqual([
      "POST /api/chat-attachments/upload",
      `POST /api/chat-attachments/${ID}/confirm`,
    ]);
    expect(seen[0].jsonBody).toEqual({ file_name: "sunrise.jpg", mime_type: "image/jpeg", file_size: 1200 });
  });

  it("throws the confirm's coded refusal and sends no release: the server already removed the row", async () => {
    const requests = serve(() => HttpResponse.json({ detail: "This file could not be read as an image.", code: "chat_photo_unreadable" }, { status: 422 }));
    xhr = installFakeXhr();

    const pending = uploadChatPhoto(jpegFile(1200));
    await vi.waitFor(() => expect(xhr!.requests).toHaveLength(1));
    xhr.last().succeed(200);

    const err = await pending.catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).code).toBe("chat_photo_unreadable");
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect((await requests.matching("/chat-attachments")).map((r) => r.method)).toEqual(["POST", "POST"]);
  });

  it("releases the photo when the confirm fails without a coded refusal", async () => {
    const requests = serve(() => HttpResponse.json({ detail: "Internal Server Error" }, { status: 500 }));
    xhr = installFakeXhr();

    const pending = uploadChatPhoto(jpegFile(1200));
    await vi.waitFor(() => expect(xhr!.requests).toHaveLength(1));
    xhr.last().succeed(200);

    await expect(pending).rejects.toBeInstanceOf(ApiError);
    await vi.waitFor(async () => expect((await requests.matching("/chat-attachments")).map((r) => r.method)).toContain("DELETE"));
  });

  it("releases the pending photo when the PUT fails, never confirming it", async () => {
    const requests = serve();
    xhr = installFakeXhr();

    const pending = uploadChatPhoto(jpegFile(1200));
    await vi.waitFor(() => expect(xhr!.requests).toHaveLength(1));
    xhr.last().fail();

    await expect(pending).rejects.toThrow("Upload failed");
    await vi.waitFor(async () => {
      const paths = (await requests.matching("/chat-attachments")).map((r) => `${r.method} ${r.path}`);
      expect(paths).toEqual(["POST /api/chat-attachments/upload", `DELETE /api/chat-attachments/${ID}`]);
    });
  });
});

describe("transformChatPhotos", () => {
  it("keeps the number and drops the URL of an expired photo", () => {
    expect(transformChatPhotos([
      { id: "a", n: 1, url: "https://cdn.test/a.jpg", width: 4, height: 3, expired: false },
      { id: "b", n: 2, url: null, expired: true },
    ])).toEqual([
      { id: "a", n: 1, url: "https://cdn.test/a.jpg", width: 4, height: 3, expired: false },
      { id: "b", n: 2, url: null, width: null, height: null, expired: true },
    ]);
    // An element's picture keeps the item that brought it.
    expect(transformChatPhotos([{ id: "c", n: 3, url: "https://cdn.test/c.jpg", expired: false, element: { slug: "logo", name: "Logo" } }]))
      .toEqual([{ id: "c", n: 3, url: "https://cdn.test/c.jpg", width: null, height: null, expired: false, element: { slug: "logo", name: "Logo" } }]);
    expect(transformChatPhotos(null)).toBeUndefined();
  });
});
