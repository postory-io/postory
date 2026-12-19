/**
 *
 * The R2 upload is two-phase and the middle leg bypasses `apiRequest` entirely:
 * a raw XMLHttpRequest PUT straight at the bucket, which MSW never sees. That
 * leg must NOT carry the bearer token (it would be handed to Cloudflare), and a
 * failure between PUT and confirm must not be reported as a success.
 */
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setAuthToken, clearAuthToken } from "@/services/api";
import { uploadFile } from "@/services/media";

import { backendPostMedia } from "@/test/factories/backend";
import { installFakeXhr } from "@/test/fakes/xhr";
import { jpegFile } from "@/test/fakes/files";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { waitFor } from "@/test/render";

// These are multi-request integration cases and the whole FE suite runs its
// files in parallel; the 5 s default trips on a loaded machine long before any
// of them is genuinely slow. Raised per FILE (not in vitest.config.mts, which is
// shared) so a real hang still fails rather than hanging the run.
vi.setConfig({ testTimeout: 30_000 });

// `lib/imageProcessing` needs createImageBitmap + OffscreenCanvas, neither of
// which jsdom has. It is a mock BOUNDARY, not a test target — §25/6.
vi.mock("@/lib/imageProcessing", async () => {
  const { mockProcessImage } = await import("@/test/fakes/canvas");
  return mockProcessImage();
});

const UPLOAD_URL = "https://media.r2.test/postory/uploads/abc?X-Amz-Signature=deadbeef";

function presignHandlers(mediaId = "media-1") {
  return [
    http.post(api("/api/posts/:postId/media/upload"), () =>
      HttpResponse.json({
        media_id: mediaId,
        upload_url: UPLOAD_URL,
        r2_key: `posts/post-1/${mediaId}.jpg`,
        public_url: `https://media.test.postory/${mediaId}.jpg`,
      }),
    ),
    http.post(api("/api/posts/:postId/media/:mediaId/confirm"), ({ params }) =>
      HttpResponse.json(
        backendPostMedia({ id: String(params.mediaId), status: "uploaded", file_size: 2_000_000 }),
      ),
    ),
  ];
}

afterEach(() => {
  clearAuthToken();
});

describe("The full media pipeline", () => {
  it("presigns, PUTs with progress, confirms — and never leaks the bearer token to R2", async () => {
    setAuthToken("tok-owner");
    server.use(...presignHandlers());
    const xhr = installFakeXhr();
    const requests = captureRequests();
    const progress: number[] = [];

    const file = jpegFile(2_000_000, "shot.jpg");
    const pending = uploadFile("post-1", file, (p) => progress.push(p));

    await waitFor(() => expect(xhr.requests).toHaveLength(1));
    const put = xhr.last();
    put.emitProgress(0, 2_000_000);
    put.emitProgress(1_000_000, 2_000_000);
    put.emitProgress(500_000, 2_000_000);
    put.emitProgress(2_000_000, 2_000_000);
    put.succeed(200);

    const media = await pending;
    xhr.restore();

    expect(media.id).toBe("media-1");
    expect(media.status).toBe("uploaded");
    // Only growth reaches the tile: 0% is its "Preparing…", a step back never shows.
    expect(progress).toEqual([50, 100]);

    // The R2 leg: the presigned URL is the credential. An Authorization header
    // here hands a Postory session token to a third party.
    expect(put.method).toBe("PUT");
    expect(put.url).toBe(UPLOAD_URL);
    expect(put.headers["Content-Type"]).toBe("image/jpeg");
    expect(Object.keys(put.headers).map((k) => k.toLowerCase())).not.toContain("authorization");

    // Both Postory legs DO carry it.
    const apiCalls = await requests.matching("/api/posts/post-1/media");
    expect(apiCalls.map((r) => r.path)).toEqual([
      "/api/posts/post-1/media/upload",
      "/api/posts/post-1/media/media-1/confirm",
    ]);
    for (const call of apiCalls) expect(call.headers.authorization).toBe("Bearer tok-owner");
  });
});

describe("A failed PUT is not a silent success", () => {
  it("rejects and never confirms, so no half-uploaded media is attached to the post", async () => {
    setAuthToken("tok-owner");
    server.use(...presignHandlers("media-orphan"));
    const xhr = installFakeXhr();
    const requests = captureRequests();

    const pending = uploadFile("post-1", jpegFile(2_000_000)).catch((e) => e);
    await waitFor(() => expect(xhr.requests).toHaveLength(1));
    xhr.last().succeed(500);

    const err = await pending;
    xhr.restore();

    expect(err).toBeInstanceOf(Error);
    expect((err as Error).message).toContain("500");
    expect(await requests.count("/confirm")).toBe(0);
    // KNOWN CONSEQUENCE, documented rather than asserted away: the presign
    // already inserted a `pending` PostMedia row and NOTHING deletes it — there
    // is no cleanup call in `media.ts`. A retry presigns a second row, so a
    // flaky network leaves orphan `pending` rows behind that only the media
    // expiry sweep reclaims.
    expect(await requests.count("/media/upload")).toBe(1);
  });

  it("rejects on a network-level XHR failure too", async () => {
    setAuthToken("tok-owner");
    server.use(...presignHandlers());
    const xhr = installFakeXhr();

    const pending = uploadFile("post-1", jpegFile(2_000_000)).catch((e) => e);
    await waitFor(() => expect(xhr.requests).toHaveLength(1));
    xhr.last().fail();

    const err = await pending;
    xhr.restore();

    expect(err).toBeInstanceOf(Error);
    expect((err as Error).message).toBe("Upload failed");
  });
});


it("uses an existing gallery attachment without another PUT or confirmation", async () => {
  const attached = backendPostMedia({ id: "already-attached", status: "uploaded" });
  server.use(http.post(api("/api/posts/:postId/media/upload"), () => HttpResponse.json({
    media_id: attached.id, upload_url: null, r2_key: "shared", public_url: attached.public_url, attached,
  })));
  const xhr = installFakeXhr();
  const requests = captureRequests();
  try {
    expect(await uploadFile("post-1", jpegFile(100))).toMatchObject(attached);
    expect(xhr.requests).toHaveLength(0);
    expect(await requests.count("/confirm")).toBe(0);
  } finally { xhr.restore(); }
});
