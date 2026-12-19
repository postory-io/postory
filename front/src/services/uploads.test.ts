/**
 * The two-phase R2 upload pipeline of `media.ts`.
 *
 * It is presign → raw `XMLHttpRequest` PUT → confirm. The PUT bypasses
 * `apiRequest` entirely (XHR is the only way to get progress events), so MSW
 * never sees it — `installFakeXhr` is what makes that leg observable. A failure
 * between PUT and confirm leaves an orphaned `pending` media row; no rollback
 * exists, which is why "confirm was NOT called" is asserted explicitly.
 *
 * `@/lib/imageProcessing` is a Canvas/OffscreenCanvas boundary, not a subject —
 * it is mocked so the size branches can be driven directly.
 */
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, setLimitErrorHandler } from "./api";
import { reorderMedia, uploadFile } from "./media";

import { processImage } from "@/lib/imageProcessing";
import { backendPostMedia } from "@/test/factories/backend";
import { jpegFile, makeFile, mp4File } from "@/test/fakes/files";
import { installFakeXhr } from "@/test/fakes/xhr";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network (MSW runs
// in-process), so a generous ceiling costs nothing and removes the only source
// of flakiness observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

vi.mock("@/lib/imageProcessing", async (importOriginal) => {
  const { mockProcessImage } = await import("@/test/fakes/canvas");
  return { ...(await importOriginal<typeof import("@/lib/imageProcessing")>()), ...mockProcessImage() };
});

const POST_ID = "9051d000-0000-4000-8000-000000000001";
const MEDIA_ID = "med1a000-0000-4000-8000-000000000002";
const MB = 1024 * 1024;

let xhr: ReturnType<typeof installFakeXhr> | null = null;

function fakeXhr() {
  xhr = installFakeXhr();
  return xhr;
}

afterEach(() => {
  xhr?.restore();
  xhr = null;
  setLimitErrorHandler(null);
});

/** Presign + confirm for post media, with a fixed media id. */
function servePostMedia() {
  const requests = captureRequests();
  server.use(
    http.post(api(`/api/posts/${POST_ID}/media/upload`), () =>
      HttpResponse.json({
        media_id: MEDIA_ID,
        upload_url: "https://r2.test.postory/upload/abc",
        r2_key: "k",
        public_url: "https://media.test.postory/abc.jpg",
      }),
    ),
    http.post(api(`/api/posts/${POST_ID}/media/${MEDIA_ID}/confirm`), () =>
      HttpResponse.json(backendPostMedia({ id: MEDIA_ID, status: "uploaded" })),
    ),
  );
  return requests;
}

describe("media.uploadFile", () => {
  it("runs presign → PUT → confirm, carrying the presigned media id into the confirm call", async () => {
    const requests = servePostMedia();
    const transport = fakeXhr();

    const pending = uploadFile(POST_ID, jpegFile(200_000));
    await vi.waitFor(() => expect(transport.requests).toHaveLength(1));
    transport.last().succeed(200);
    const media = await pending;

    const seen = await requests.matching("/media");
    expect(seen.map((r) => r.path)).toEqual([
      `/api/posts/${POST_ID}/media/upload`,
      `/api/posts/${POST_ID}/media/${MEDIA_ID}/confirm`,
    ]);
    expect(transport.last().url).toBe("https://r2.test.postory/upload/abc");
    expect(transport.last().method).toBe("PUT");
    expect(media.id).toBe(MEDIA_ID);
  });

  it("refuses an image still over 8 MB after compression, before any network call", async () => {
    const requests = servePostMedia();
    const transport = fakeXhr();

    await expect(uploadFile(POST_ID, jpegFile(9 * MB))).rejects.toThrow(/too large/i);

    expect(await requests.count()).toBe(0);
    expect(transport.requests).toHaveLength(0);
  });

  it("accepts an image of exactly 8 MB — the boundary is `>`, not `>=`", async () => {
    servePostMedia();
    const transport = fakeXhr();

    const pending = uploadFile(POST_ID, jpegFile(8 * MB));
    await vi.waitFor(() => expect(transport.requests).toHaveLength(1));
    transport.last().succeed(200);

    await expect(pending).resolves.toMatchObject({ id: MEDIA_ID });
  });

  it("never runs a video through the image processor", async () => {
    const requests = servePostMedia();
    const transport = fakeXhr();
    const video = mp4File(4 * MB);

    const pending = uploadFile(POST_ID, video);
    await vi.waitFor(() => expect(transport.requests).toHaveLength(1));
    transport.last().succeed(200);
    await pending;

    expect(vi.mocked(processImage)).not.toHaveBeenCalled();
    const [presign] = await requests.matching("/media/upload");
    expect(presign.jsonBody).toEqual({
      file_name: "clip.mp4",
      mime_type: "video/mp4",
      file_size: 4 * MB,
      content_md5: expect.stringMatching(/^[0-9a-f]{32}$/),
    });
  });

  // Both codes the presign route can raise: the per-file size cap and the
  // rolling 24h byte allowance. A code the FE guard doesn't know throws a raw
  // `POST … → 429: {…}` at the composer instead of opening the dialog.
  it.each(["video_size_limit", "upload_bytes_daily_limit"])(
    "opens the upgrade dialog and never touches R2 when the presign returns %s",
    async (code) => {
      const seen = vi.fn();
      setLimitErrorHandler(seen);
      const transport = fakeXhr();
      server.use(
        http.post(api(`/api/posts/${POST_ID}/media/upload`), () =>
          HttpResponse.json({ detail: { code } }, { status: 429 }),
        ),
      );

      await expect(uploadFile(POST_ID, jpegFile(200_000))).rejects.toBeInstanceOf(ApiError);

      expect(seen).toHaveBeenCalledTimes(1);
      expect(seen.mock.calls[0][0]).toMatchObject({ code });
      expect(transport.requests).toHaveLength(0);
    },
  );

  it("rejects with the R2 status and does NOT confirm — confirming an unwritten object would show a broken image", async () => {
    const requests = servePostMedia();
    const transport = fakeXhr();

    const pending = uploadFile(POST_ID, jpegFile(200_000));
    await vi.waitFor(() => expect(transport.requests).toHaveLength(1));
    transport.last().succeed(403);

    await expect(pending).rejects.toThrow("Upload failed with status 403");
    expect(await requests.count("/confirm")).toBe(0);
  });

  it("rejects on a network-level XHR error", async () => {
    servePostMedia();
    const transport = fakeXhr();

    const pending = uploadFile(POST_ID, jpegFile(200_000));
    await vi.waitFor(() => expect(transport.requests).toHaveLength(1));
    transport.last().fail();

    await expect(pending).rejects.toThrow("Upload failed");
  });

  it("reports whole-percent progress, and survives having no progress callback", async () => {
    servePostMedia();
    const transport = fakeXhr();
    const onProgress = vi.fn();

    const pending = uploadFile(POST_ID, jpegFile(200_000), onProgress);
    await vi.waitFor(() => expect(transport.requests).toHaveLength(1));
    transport.last().emitProgress(0, 3);
    transport.last().emitProgress(1, 3);
    transport.last().emitProgress(3, 3);
    transport.last().succeed(200);
    await pending;

    expect(onProgress.mock.calls.map((c) => c[0])).toEqual([33, 100]);
    for (const [value] of onProgress.mock.calls) expect(Number.isInteger(value)).toBe(true);

    const second = uploadFile(POST_ID, jpegFile(200_000));
    await vi.waitFor(() => expect(transport.requests).toHaveLength(2));
    expect(() => transport.last().emitProgress(1, 2)).not.toThrow();
    transport.last().succeed(200);
    await second;
  });

  it("PUTs with the PROCESSED content type, not the original", async () => {
    // `processImage` can transcode; sending the original type makes R2 serve the
    // object with a mime type the bytes do not match.
    servePostMedia();
    const transport = fakeXhr();
    const converted = makeFile("photo.jpg", { type: "image/webp", size: 90_000 });
    vi.mocked(processImage).mockResolvedValueOnce(converted);

    const pending = uploadFile(POST_ID, jpegFile(200_000));
    await vi.waitFor(() => expect(transport.requests).toHaveLength(1));
    transport.last().succeed(200);
    await pending;

    expect(transport.last().headers["Content-Type"]).toBe("image/webp");
  });
});

describe("media.reorderMedia", () => {
  it("PUTs the ids in the order the user dropped them", async () => {
    const requests = captureRequests();
    server.use(
      http.put(api(`/api/posts/${POST_ID}/media/reorder`), async ({ request }) => {
        const body = (await request.json()) as { media_ids: string[] };
        return HttpResponse.json(
          body.media_ids.map((id, position) => backendPostMedia({ id, position })),
        );
      }),
    );

    const result = await reorderMedia(POST_ID, ["c", "a", "b"]);

    const [req] = await requests.matching("/media/reorder");
    expect(req.method).toBe("PUT");
    expect(req.jsonBody).toEqual({ media_ids: ["c", "a", "b"] });
    expect(result.map((m) => m.id)).toEqual(["c", "a", "b"]);
  });
});
