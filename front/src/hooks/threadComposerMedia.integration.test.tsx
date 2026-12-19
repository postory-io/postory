/**
 * per-part media upload, end to end.
 *
 * The whole pipeline runs for real: `useThreadComposer` -> `services/media`
 * (`requestUpload` -> XHR PUT -> `confirmUpload`) -> `services/api`; a video
 * over 16 MB goes resumable through the media library instead
 * (`uploadLibraryFile` -> part PUTs -> `attachFromLibrary`). Only the
 * three things jsdom cannot do are doubled — the canvas-based image resizer,
 * `XMLHttpRequest` (progress uploads are invisible to MSW), and `sonner`.
 *
 * Two invariants are worth a full-stack test rather than a unit test:
 *   - media for ALL parts uploads to ONE post id, and the part -> media link
 *     only materialises in `toPartInputs()`. A mix-up publishes part 2's photo
 *     under part 1.
 *   - the 4 GB video cap (the same for every plan) is enforced BEFORE any
 *     request is issued, so nobody uploads gigabytes just to be told no.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { useThreadComposer } from "@/hooks/useThreadComposer";
import { setLimitErrorHandler, type LimitErrorDetail } from "@/services/api";

import { makeUser } from "@/test/factories/user";
import { makeFile, pngFile } from "@/test/fakes/files";
import { installFakeXhr, type XhrFake } from "@/test/fakes/xhr";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { IntlWrapper, makeAuthValue } from "@/test/render/providers";
import { describeCrossStack, readContract } from "@/test/support/backend";

vi.mock("@/lib/imageProcessing", async () =>
  (await import("@/test/fakes/canvas")).mockProcessImage(),
);
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const MB = 1024 * 1024;

/** The container evaluates the media/service graph lazily on the first test. */
const SLOW = 30_000;

let xhr: XhrFake;
let limitDetails: LimitErrorDetail[];

function wrapperFor(plan: string) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <IntlWrapper>
        <AuthContext.Provider value={makeAuthValue({ user: makeUser({ plan }) })}>
          {children}
        </AuthContext.Provider>
      </IntlWrapper>
    );
  };
}

function mountComposer(plan = "free", platform = "threads") {
  const ensurePostId = vi.fn(async () => "post-1");
  const view = renderHook(
    () =>
      useThreadComposer({
        postId: null,
        platform,
        initialParts: [
          { content: "part one", media: [] },
          { content: "part two", media: [] },
        ],
        ensurePostId,
      }),
    { wrapper: wrapperFor(plan) },
  );
  return { ...view, ensurePostId };
}

beforeEach(() => {
  xhr = installFakeXhr();
  limitDetails = [];
  setLimitErrorHandler((d) => limitDetails.push(d));
});

afterEach(() => {
  xhr.restore();
  setLimitErrorHandler(null);
});


describe("thread composer media, end to end", () => {
  it("Uploads at most 3 at a time and lands every file on the part it was dropped on", async () => {
    const { result } = mountComposer("pro");
    const [partA, partB] = result.current.parts.map((p) => p.key);

    await act(async () => {
      await result.current.addFiles(
        partA,
        [1, 2, 3, 4, 5].map((n) => pngFile(120_000, `a${n}.png`)),
      );
    });

    // MAX_CONCURRENT = 3. Firing all five would blow through the browser's
    // per-host connection budget and stall the composer.
    await waitFor(() => expect(xhr.requests).toHaveLength(3), { timeout: 15_000 });
    expect(xhr.requests).toHaveLength(3);

    await act(async () => {
      xhr.requests.slice(0, 3).forEach((r) => r.succeed(200));
    });
    // The 4th and 5th only start as earlier ones settle (`finally` -> processQueue).
    await waitFor(() => expect(xhr.requests).toHaveLength(5), { timeout: 15_000 });
    await act(async () => {
      xhr.requests.slice(3).forEach((r) => r.succeed(200));
    });
    await waitFor(() => expect(result.current.parts[0].media).toHaveLength(5), { timeout: 15_000 });

    await act(async () => {
      await result.current.addFiles(partB, [pngFile(120_000, "b1.png")]);
    });
    await waitFor(() => expect(xhr.requests).toHaveLength(6), { timeout: 15_000 });
    await act(async () => {
      xhr.requests.at(-1)!.succeed(200);
    });
    await waitFor(() => expect(result.current.parts[1].media).toHaveLength(1), { timeout: 15_000 });

    const inputs = result.current.toPartInputs();
    expect(inputs[0].mediaIds).toHaveLength(5);
    expect(inputs[1].mediaIds).toHaveLength(1);
    // The link is per-part: no id may appear under both.
    expect(inputs[0].mediaIds).not.toContain(inputs[1].mediaIds![0]);
    expect(inputs.map((p) => p.content)).toEqual(["part one", "part two"]);
  }, SLOW);

  it("Every part's media targets the ONE lazily-created post id", async () => {
    const requests = captureRequests();
    const { result, ensurePostId } = mountComposer("pro");
    const [partA, partB] = result.current.parts.map((p) => p.key);

    await act(async () => {
      await result.current.addFiles(partA, [pngFile(120_000, "a.png")]);
    });
    await waitFor(() => expect(xhr.requests).toHaveLength(1), { timeout: 15_000 });
    await act(async () => {
      xhr.requests[0].succeed(200);
    });
    await act(async () => {
      await result.current.addFiles(partB, [pngFile(120_000, "b.png")]);
    });
    await waitFor(() => expect(xhr.requests).toHaveLength(2), { timeout: 15_000 });

    // Lazily created once and memoised — a second create would orphan the first
    // post row and split the thread's media across two posts.
    expect(ensurePostId).toHaveBeenCalledTimes(1);
    const uploads = await requests.matching("/media/upload");
    expect(uploads).toHaveLength(2);
    expect(new Set(uploads.map((r) => r.path))).toEqual(
      new Set(["/api/posts/post-1/media/upload"]),
    );
  }, SLOW);
});


describe("single video cap (pay-as-you-go)", () => {
  it("A Free user's 101 MB video uploads — resumable, through the library", async () => {
    const requests = captureRequests();
    server.use(
      http.post(api("/api/media-library/upload"), () =>
        HttpResponse.json({ asset_id: "asset-1", multipart: true }),
      ),
      http.get(api("/api/media-library/asset-1/parts"), () =>
        HttpResponse.json({
          part_size: 101 * MB,
          received: [],
          upload_urls: { "1": "https://r2.test.postory/part/1" },
        }),
      ),
    );
    const { result } = mountComposer("free");
    const partA = result.current.parts[0].key;

    await act(async () => {
      await result.current.addFiles(partA, [
        makeFile("clip.mp4", { type: "video/mp4", size: 101 * MB }),
      ]);
    });

    // Not refused client-side: the library upload starts and its part PUT goes out.
    await waitFor(() => expect(xhr.requests).toHaveLength(1));
    const [started] = await requests.matching("/api/media-library/upload");
    expect(started.jsonBody).toMatchObject({
      file_size: 101 * MB,
      resumable: true,
      keep_in_library: false,
    });
    const { toast } = await import("sonner");
    expect(toast.error).not.toHaveBeenCalled();
    expect(limitDetails).toHaveLength(0);
  }, SLOW);

  it("a 4.1 GB video is refused with a plain toast and issues NO request", async () => {
    const requests = captureRequests();
    const { result, ensurePostId } = mountComposer("free");
    const partA = result.current.parts[0].key;

    await act(async () => {
      await result.current.addFiles(partA, [
        makeFile("huge.mp4", { type: "video/mp4", size: 4.1 * 1024 * MB }),
      ]);
    });

    const { toast } = await import("sonner");
    // Nothing may be uploaded, and the post must not even be created — a 4 GB
    // PUT that ends in a rejection is the exact waste this guard prevents. No
    // dialog either: there is no bigger tier to upgrade to.
    expect(await requests.count("/media/upload")).toBe(0);
    expect(xhr.requests).toHaveLength(0);
    expect(ensurePostId).not.toHaveBeenCalled();
    expect(result.current.parts[0].media).toHaveLength(0);
    expect(limitDetails).toHaveLength(0);
    expect(toast.error).toHaveBeenCalledWith("huge.mp4 exceeds the 4 GB video limit");
  }, SLOW);

  it("a legacy paid slug's 4.1 GB video is refused the same way", async () => {
    const { result } = mountComposer("creator");
    const partA = result.current.parts[0].key;

    await act(async () => {
      await result.current.addFiles(partA, [
        makeFile("huge.mp4", { type: "video/mp4", size: 4.1 * 1024 * MB }),
      ]);
    });

    const { toast } = await import("sonner");
    expect(xhr.requests).toHaveLength(0);
    expect(limitDetails).toHaveLength(0);
    expect(toast.error).toHaveBeenCalled();
  }, SLOW);

  /**
   * `video_size_limit` is the BACKEND's own LimitExceeded code — the upgrade
   * dialog and the billing funnel group on it. I38 asserts it as a bare literal,
   * which would survive a backend rename, so it is re-checked against the
   * generated contract. Skips inside the `front` container (no `back/` mount).
   */
});
