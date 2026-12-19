/**
 * The two composer upload queues.
 *
 * Both enforce the same user-visible rules — MAX_MEDIA_PER_POST media per post, one video, at
 * most 3 concurrent uploads — but `useSessionMediaUpload` also has to create the
 * shadow post the media hangs off, lazily and exactly once.
 *
 * Same-turn admission, retry identity and reset/unmount lifetimes are covered
 * alongside the shared queue concurrency and lazy shadow behavior.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { ApiError } from "@/services/api";
import { ImageProcessingError } from "@/lib/imageProcessing";
import { createSessionShadow } from "@/services/posts";
import { deleteMedia, getPostMedia, uploadFile } from "@/services/media";
import { limitDetail } from "@/test/factories/billing";
import { makePostMedia, makeVideoMedia } from "@/test/factories/posts";
import { makeUser } from "@/test/factories/user";
import { mp4File, pngFile, pdfFile, movFileNoType } from "@/test/fakes/files";
import { IntlWrapper, makeAuthValue } from "@/test/render/providers";
import { deferredQueue } from "@/test/support/deferred";
import type { PostMedia } from "@/types/post";

import { MAX_MEDIA_PER_POST, useMediaUpload } from "./useMediaUpload";
import { useSessionMediaUpload } from "./useSessionMediaUpload";

vi.mock("@/services/media", () => ({
  uploadFile: vi.fn(),
  deleteMedia: vi.fn(async () => {}),
  reorderMedia: vi.fn(async () => []),
  getPostMedia: vi.fn(async () => []),
}));
vi.mock("@/services/posts", () => ({ createSessionShadow: vi.fn() }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const upload = vi.mocked(uploadFile);

/** The wire shape `uploadFile` resolves with. */
function uploaded(id = "m-new", mediaType: "image" | "video" = "image") {
  return {
    id,
    public_url: `https://cdn/${id}`,
    media_type: mediaType,
    mime_type: mediaType === "video" ? "video/mp4" : "image/png",
    file_size: 1000,
    file_name: "file",
    status: "ready",
    position: 0,
    uploaded_at: "2026-07-15T10:30:00Z",
    expires_at: null,
  };
}

/**
 * The exact error `apiRequest` throws for the structured 429 the presign route
 * returns once the rolling 24h upload allowance is spent — including the
 * `POST … → 429: {…}` message the tile used to render verbatim.
 */
function uploadLimitError(postId = "post-1") {
  return new ApiError(
    429,
    limitDetail({
      code: "upload_bytes_daily_limit",
      metric: "upload_bytes_daily",
      current: 2_096_103_424,
      limit: 2_097_152_000,
      upgrade_message: "You've used your 2000 MB daily upload allowance.",
    }),
    { method: "POST", endpoint: `/api/posts/${postId}/media/upload` },
  );
}

function authWrapper(plan = "creator") {
  return function Wrapper({ children }: { children: React.ReactNode }) {
    const tree = (
      <AuthContext.Provider value={makeAuthValue({ user: makeUser({ plan }) })}>
        {children}
      </AuthContext.Provider>
    );
    return <IntlWrapper>{tree}</IntlWrapper>;
  };
}

function mountPostUpload(initial: PostMedia[] = [], plan = "creator") {
  return renderHook(() => useMediaUpload("post-1", initial), { wrapper: authWrapper(plan) });
}

beforeEach(() => {
  upload.mockResolvedValue(uploaded() as never);
  vi.mocked(getPostMedia).mockResolvedValue([] as never);
});

describe("useMediaUpload — the MAX_MEDIA_PER_POST cap", () => {
  it("refuses the batch outright once the post is full", async () => {
    const full = Array.from({ length: MAX_MEDIA_PER_POST }, (_, i) => makePostMedia({ id: `m${i}` }));
    const { toast } = await import("sonner");
    const { result } = mountPostUpload(full);

    act(() => result.current.addFiles([pngFile()]));

    expect(toast.error).toHaveBeenCalledWith(`Maximum ${MAX_MEDIA_PER_POST} media per post`);
    expect(upload).not.toHaveBeenCalled();
  });

  it("counts in-flight uploads against the cap, not just saved media", async () => {
    // Otherwise a fast double-drop lands two files past the cap on a nearly full post.
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const twoShort = Array.from({ length: MAX_MEDIA_PER_POST - 2 }, (_, i) => makePostMedia({ id: `m${i}` }));
    const { toast } = await import("sonner");
    const { result } = mountPostUpload(twoShort);

    act(() => result.current.addFiles([pngFile(), pngFile()]));
    await waitFor(() => expect(result.current.uploads).toHaveLength(2));

    act(() => result.current.addFiles([pngFile(), pngFile(), pngFile()]));
    expect(toast.error).toHaveBeenCalledWith(`Maximum ${MAX_MEDIA_PER_POST} media per post`);
    expect(upload).toHaveBeenCalledTimes(2);
  });

  it("reserves capacity synchronously across two drops in one turn", () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const twoShort = Array.from({ length: MAX_MEDIA_PER_POST - 2 }, (_, i) => makePostMedia({ id: `m${i}` }));
    const { result } = mountPostUpload(twoShort);
    act(() => {
      result.current.addFiles([pngFile(), pngFile()]);
      result.current.addFiles([pngFile(), pngFile()]);
    });
    expect(upload).toHaveBeenCalledTimes(2);
    expect(result.current.uploads).toHaveLength(2);
  });

  it("frees the slot a failed upload was holding", async () => {
    upload.mockRejectedValue(new Error("network"));
    const nine = Array.from({ length: 9 }, (_, i) => makePostMedia({ id: `m${i}` }));
    const { result } = mountPostUpload(nine);

    await act(async () => {
      result.current.addFiles([pngFile()]);
    });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));

    upload.mockResolvedValue(uploaded("m-ok") as never);
    await act(async () => {
      result.current.addFiles([pngFile()]);
    });
    expect(upload).toHaveBeenCalledTimes(2);
  });
});

describe("useMediaUpload — the queue", () => {
  it("runs three uploads at a time and starts the fourth as one finishes", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const { result } = mountPostUpload();

    act(() => result.current.addFiles([pngFile(), pngFile(), pngFile(), pngFile(), pngFile()]));
    expect(upload).toHaveBeenCalledTimes(3);

    await act(async () => {
      pending.at(0).resolve(uploaded("m-0"));
      await Promise.resolve();
    });
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(4));
  });

  it("replaces a re-uploaded media id instead of showing it twice", async () => {
    const existing = makePostMedia({ id: "m-dupe" });
    upload.mockResolvedValue(uploaded("m-dupe") as never);
    const { result } = mountPostUpload([existing]);

    await act(async () => {
      result.current.addFiles([pngFile()]);
    });

    await waitFor(() => expect(result.current.media).toHaveLength(1));
    expect(result.current.media[0].publicUrl).toBe("https://cdn/m-dupe");
  });

  it("empties everything on reset so the next post starts clean", async () => {
    const { result } = mountPostUpload([makePostMedia()]);
    await act(async () => {
      result.current.addFiles([pngFile()]);
    });

    act(() => result.current.reset());

    expect(result.current.media).toEqual([]);
    expect(result.current.uploads).toEqual([]);
    expect(result.current.isUploading).toBe(false);
  });

  // A second press before React commits must not duplicate the upload.
  it("Retrying twice uploads the file once", async () => {
    upload.mockRejectedValueOnce(new Error("network"));
    upload.mockResolvedValue(uploaded("m-retry") as never);
    const { result } = mountPostUpload();
    await act(async () => {
      result.current.addFiles([pngFile()]);
    });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));
    const id = result.current.uploads[0].id;
    const before = upload.mock.calls.length;

    await act(async () => {
      result.current.retryUpload(id);
      result.current.retryUpload(id);
    });

    expect(upload.mock.calls.length).toBe(before + 1);
  });
});

// (as on the Studio card): Retry skipped the limits a normal add
// meets — on X, after a 503 on one file and others added, Retry saved a fifth. It reads the post as it is now.
describe("useMediaUpload — Retry meets the post's limits", () => {
  it.each([
    ["the post's places", pngFile, 3, "Maximum 4 media per post"],
    ["the post's one video", mp4File, 0, "Only one video per post"],
  ] as const)("Retry is held by %s filled since the failure", async (_name, file, held, message) => {
    const { toast } = await import("sonner");
    const media = Array.from({ length: held }, (_, i) => makePostMedia({ id: `m${i}` }));
    upload.mockRejectedValueOnce(new ApiError(503, "Unavailable"));
    upload.mockResolvedValueOnce(uploaded("m-other", file === mp4File ? "video" : "image") as never);
    const { result } = renderHook(() => useMediaUpload("post-1", media, undefined, 4, 1), { wrapper: authWrapper() });

    await act(async () => { result.current.addFiles([file()]); });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));
    await act(async () => { result.current.addFiles([file()]); });
    await waitFor(() => expect(result.current.media).toHaveLength(held + 1));
    vi.mocked(toast.error).mockClear();

    act(() => result.current.retryUpload(result.current.uploads[0].id));

    expect(toast.error).toHaveBeenCalledWith(message);
    expect(result.current.uploads[0]).toMatchObject({ status: "error", error: message });
    expect(upload).toHaveBeenCalledTimes(2);
    expect(result.current.media).toHaveLength(held + 1);
  });

  it("with room left, Retry uploads as before", async () => {
    upload.mockRejectedValueOnce(new ApiError(503, "Unavailable"));
    upload.mockResolvedValue(uploaded("m-retry") as never);
    const media = Array.from({ length: 2 }, (_, i) => makePostMedia({ id: `m${i}` }));
    const { result } = renderHook(() => useMediaUpload("post-1", media, undefined, 4, 1), { wrapper: authWrapper() });

    await act(async () => { result.current.addFiles([pngFile()]); });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));

    await act(async () => { result.current.retryUpload(result.current.uploads[0].id); });

    await waitFor(() => expect(result.current.media).toHaveLength(3));
    expect(result.current.uploads).toEqual([]);
    expect(upload).toHaveBeenCalledTimes(2);
  });
});

describe("useMediaUpload — file rules", () => {
  it("rejects one unsupported file without dropping the rest of the batch", async () => {
    const { toast } = await import("sonner");
    const { result } = mountPostUpload();

    await act(async () => {
      result.current.addFiles([pdfFile(), pngFile()]);
    });

    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("Unsupported file type"));
    expect(upload).toHaveBeenCalledTimes(1);
  });

  it("refuses an empty file before any request, in the server's words, with no tile to retry", async () => {
    const { toast } = await import("sonner");
    const { result } = mountPostUpload();

    await act(async () => {
      result.current.addFiles([new File([], "empty.mp4", { type: "video/mp4" }), pngFile()]);
    });

    expect(toast.error).toHaveBeenCalledWith("empty.mp4: Uploaded file is empty");
    expect(upload).toHaveBeenCalledTimes(1);
    expect(upload.mock.calls[0][1].name).not.toBe("empty.mp4");
  });

  it("rescues a .mov the browser reported with no mime type at all", async () => {
    // Safari does this routinely; without the re-wrap the user's video is
    // rejected as "unsupported".
    const { result } = mountPostUpload();

    await act(async () => {
      result.current.addFiles([movFileNoType()]);
    });

    expect(upload).toHaveBeenCalledTimes(1);
    expect((upload.mock.calls[0][1] as File).type).toBe("video/quicktime");
  });

  it("keeps the post to one video while still uploading the images beside it", async () => {
    const { toast } = await import("sonner");
    const { result } = mountPostUpload([makeVideoMedia()]);

    await act(async () => {
      result.current.addFiles([mp4File(), pngFile()]);
    });

    expect(toast.error).toHaveBeenCalledWith("Only one video per post");
    expect(upload).toHaveBeenCalledTimes(1);
  });

  it("rejects the second video of the SAME batch", async () => {
    const { toast } = await import("sonner");
    const { result } = mountPostUpload();

    await act(async () => {
      result.current.addFiles([mp4File(), mp4File()]);
    });

    expect(toast.error).toHaveBeenCalledWith("Only one video per post");
    expect(upload).toHaveBeenCalledTimes(1);
  });

  it("rejects a second video queued while the first is still uploading", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const { result } = mountPostUpload();

    act(() => result.current.addFiles([mp4File()]));
    await waitFor(() => expect(result.current.uploads).toHaveLength(1));

    await act(async () => {
      result.current.addFiles([mp4File()]);
    });

    expect(upload).toHaveBeenCalledTimes(1);
  });
});

describe("useMediaUpload — the networks' video cap", () => {
  it("takes several videos where the composer's networks do (an Instagram carousel), counting the held ones", async () => {
    const { toast } = await import("sonner");
    const { result } = renderHook(
      () => useMediaUpload("post-1", [makeVideoMedia()], undefined, 20, 3),
      { wrapper: authWrapper() },
    );

    // One held + two more = the cap of 3; the fourth video is refused, the photo goes.
    await act(async () => {
      result.current.addFiles([mp4File(), mp4File(), mp4File(), pngFile()]);
    });

    expect(upload).toHaveBeenCalledTimes(3);
    expect(toast.error).toHaveBeenCalledWith("Maximum 3 videos per post");
  });

  it("keeps one video when no network takes more", async () => {
    const { toast } = await import("sonner");
    const { result } = renderHook(
      () => useMediaUpload("post-1", [], undefined, 4, 1),
      { wrapper: authWrapper() },
    );

    await act(async () => {
      result.current.addFiles([mp4File(), mp4File()]);
    });

    expect(upload).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith("Only one video per post");
  });
});

describe("useMediaUpload — a plan limit on the presign", () => {
  it("shows a short human error on the tile, not the raw 429 dump", async () => {
    // apiRequest already opened the global upgrade dialog, so the tile must not
    // repeat it as `POST /api/posts/… → 429: {"code":…}` beside a generic toast.
    upload.mockRejectedValue(uploadLimitError());
    const { toast } = await import("sonner");
    const { result } = mountPostUpload();

    await act(async () => {
      result.current.addFiles([pngFile()]);
    });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));

    expect(result.current.uploads[0].error).toBe("Upload limit reached");
    expect(result.current.uploads[0].error).not.toMatch(/429|\/media\/upload/);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("still surfaces an ordinary upload failure the usual way", async () => {
    // The suppression is scoped to limit errors — a network failure has no
    // dialog behind it, so losing the toast would leave the user with nothing.
    upload.mockRejectedValue(new Error("network"));
    const { toast } = await import("sonner");
    const { result } = mountPostUpload();

    await act(async () => {
      result.current.addFiles([pngFile()]);
    });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));

    // The raw error text never reaches the user: a retry line naming the file does.
    expect(result.current.uploads[0].error).toBe("photo.png didn't upload. Try again.");
    expect(toast.error).toHaveBeenCalledWith("photo.png didn't upload. Try again.");
  });

  it("names a file the browser can't read as an image, by its code", async () => {
    upload.mockRejectedValue(new ImageProcessingError("image_unreadable", "photo.png can't be decoded as an image"));
    const { result } = mountPostUpload();

    await act(async () => {
      result.current.addFiles([pngFile()]);
    });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));

    expect(result.current.uploads[0].error).toBe("photo.png can't be read as an image — it may be damaged.");
  });

  it("says an upload endpoint's refusal in its own words, with the file name", async () => {
    upload.mockRejectedValue(new ApiError(413, "File too large. Max 8MB for images"));
    const { result } = mountPostUpload();

    await act(async () => {
      result.current.addFiles([pngFile()]);
    });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));

    expect(result.current.uploads[0].error).toBe("photo.png: File too large. Max 8MB for images");
  });

  // A refusal the same file meets on every try marks the tile
  // non-retryable (as the Media page queue, `isFinalRefusal`); a transient one keeps Retry.
  it.each([
    ["413", () => new ApiError(413, "File too large. Max 8MB for images"), false],
    ["422", () => new ApiError(422, "Uploaded file is empty"), false],
    ["the size check before upload", () => new ImageProcessingError("image_too_large", "too large"), false],
    ["a network failure", () => new Error("network"), true],
    ["a 500", () => new ApiError(500, "boom"), true],
  ])("after %s the tile is retryable: %s", async (_label, error, retryable) => {
    upload.mockRejectedValue(error());
    const { result } = mountPostUpload();

    await act(async () => {
      result.current.addFiles([pngFile()]);
    });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));

    expect(result.current.uploads[0].retryable).toBe(retryable);
  });
});

describe("useSessionMediaUpload — lazy shadow post", () => {
  const onShadowCreated = vi.fn();

  function mountSession(dbPostId: string | null = null) {
    return renderHook(
      () => useSessionMediaUpload("sess-1", "sp-1", dbPostId, onShadowCreated),
      { wrapper: authWrapper() },
    );
  }

  beforeEach(() => {
    onShadowCreated.mockClear();
    vi.mocked(createSessionShadow).mockResolvedValue({ db_post_id: "post-9" } as never);
  });

  it("creates the shadow post once for two concurrent drops", async () => {
    // Two shadow posts means half the media hangs off a post the session will
    // never publish.
    const { result } = mountSession();

    await act(async () => {
      await Promise.all([
        result.current.addFiles([pngFile()]),
        result.current.addFiles([pngFile()]),
      ]);
    });

    expect(createSessionShadow).toHaveBeenCalledTimes(1);
    expect(onShadowCreated).toHaveBeenCalledTimes(1);
  });

  it("takes the card's networks' cap: 20 on an Instagram card, not the old 10", async () => {
    const { toast } = await import("sonner");
    vi.mocked(getPostMedia).mockResolvedValue(
      Array.from({ length: 19 }, (_, i) => ({ ...uploaded(`m${i}`), position: i })) as never,
    );
    const { result } = renderHook(
      () => useSessionMediaUpload("sess-1", "sp-1", "post-existing", onShadowCreated, null, 20),
      { wrapper: authWrapper() },
    );
    await waitFor(() => expect(result.current.media).toHaveLength(19));

    await act(async () => {
      await result.current.addFiles([pngFile(), pngFile()]);
    });

    expect(result.current.maxMedia).toBe(20);
    expect(upload).toHaveBeenCalledTimes(1);
    expect(toast.warning).toHaveBeenCalledWith("1 file wasn't added: only 1 more fit this post.");
  });

  it("an X card stops at X's 4", async () => {
    const { toast } = await import("sonner");
    vi.mocked(getPostMedia).mockResolvedValue(
      Array.from({ length: 4 }, (_, i) => ({ ...uploaded(`m${i}`), position: i })) as never,
    );
    const { result } = renderHook(
      () => useSessionMediaUpload("sess-1", "sp-1", "post-existing", onShadowCreated, null, 4),
      { wrapper: authWrapper() },
    );
    await waitFor(() => expect(result.current.media).toHaveLength(4));

    await act(async () => {
      await result.current.addFiles([pngFile()]);
    });

    expect(toast.error).toHaveBeenCalledWith("Maximum 4 media per post");
    expect(upload).not.toHaveBeenCalled();
  });

  it("an Instagram card takes several videos beside photos, up to its networks' max", async () => {
    const { toast } = await import("sonner");
    vi.mocked(getPostMedia).mockResolvedValue([{ ...uploaded("v0", "video"), position: 0 }] as never);
    const { result } = renderHook(
      () => useSessionMediaUpload("sess-1", "sp-1", "post-existing", onShadowCreated, null, 20, 3),
      { wrapper: authWrapper() },
    );
    await waitFor(() => expect(result.current.media).toHaveLength(1));

    await act(async () => {
      await result.current.addFiles([mp4File(), pngFile(), mp4File(), mp4File()]);
    });

    // One held + two more = the cap of 3; the fourth video is refused, the photo goes.
    expect(upload).toHaveBeenCalledTimes(3);
    expect(toast.error).toHaveBeenCalledWith("Maximum 3 videos per post");
  });

  it("an X card still takes one video", async () => {
    const { toast } = await import("sonner");
    const { result } = renderHook(
      () => useSessionMediaUpload("sess-1", "sp-1", "post-existing", onShadowCreated, null, 4, 1),
      { wrapper: authWrapper() },
    );

    await act(async () => {
      await result.current.addFiles([mp4File(), mp4File()]);
    });

    expect(upload).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith("Only one video per post");
  });

  it("reuses the post id it was handed instead of creating one", async () => {
    const { result } = mountSession("post-existing");

    await act(async () => {
      await result.current.addFiles([pngFile()]);
    });

    expect(createSessionShadow).not.toHaveBeenCalled();
    expect(upload.mock.calls[0][0]).toBe("post-existing");
  });

  it("does not call the API to delete media before a post exists", async () => {
    const { deleteMedia } = await import("@/services/media");
    const { result } = mountSession();

    await act(async () => {
      await result.current.deleteMedia("m1");
    });

    expect(deleteMedia).not.toHaveBeenCalled();
  });

  // A shadow-post failure must error the rows, not leave them spinning with no
  // retry/cancel while holding one of the post's media slots.
  it("a failed shadow creation errors the rows instead of hanging them", async () => {
    vi.mocked(createSessionShadow).mockRejectedValue(new Error("500"));
    const { toast } = await import("sonner");
    const { result } = mountSession();

    await act(async () => {
      await expect(result.current.addFiles([pngFile()])).resolves.toBeUndefined();
    });

    expect(result.current.uploads[0]?.status).toBe("error");
    expect(result.current.isUploading).toBe(false);
    expect(toast.error).toHaveBeenCalledWith("Couldn't start media upload");
  });

  it("the failed batch is not silently uploaded by the next one", async () => {
    vi.mocked(createSessionShadow).mockRejectedValueOnce(new Error("500"));
    const { result } = mountSession();
    await act(async () => {
      await result.current.addFiles([pngFile(120_000, "first.png")]);
    });

    vi.mocked(createSessionShadow).mockResolvedValue({ db_post_id: "post-9" } as never);
    await act(async () => {
      await result.current.addFiles([pngFile(120_000, "second.png")]);
    });

    expect(upload).toHaveBeenCalledTimes(1);
    expect((upload.mock.calls[0][1] as File).name).toBe("second.png");
  });

  it("a second video is refused while the first is still uploading", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const { toast } = await import("sonner");
    const { result } = mountSession("post-existing");

    await act(async () => {
      await result.current.addFiles([mp4File()]);
    });
    await act(async () => {
      await result.current.addFiles([mp4File()]);
    });

    expect(upload).toHaveBeenCalledTimes(1);
    expect(toast.error).toHaveBeenCalledWith("Only one video per post");
  });

  it("a plan limit errors the row without the raw dump or a second toast", async () => {
    upload.mockRejectedValue(uploadLimitError("post-existing"));
    const { toast } = await import("sonner");
    const { result } = mountSession("post-existing");

    await act(async () => {
      await result.current.addFiles([pngFile()]);
    });
    await waitFor(() => expect(result.current.uploads[0]?.status).toBe("error"));

    expect(result.current.uploads[0].error).toBe("Upload limit reached");
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe("useMediaUpload appendMedia with a replaced media (an AI image edit)", () => {
  it("puts the new image in the old one's slot, drops the old one, deletes nothing on the server", () => {
    const { result } = mountPostUpload([
      makePostMedia({ id: "old", position: 0 }),
      makePostMedia({ id: "b", position: 1 }),
    ]);
    act(() => result.current.appendMedia([makePostMedia({ id: "new", position: 2 })], "old"));
    expect(result.current.media.map((m) => [m.id, m.position])).toEqual([["new", 0], ["b", 1]]);
    expect(vi.mocked(deleteMedia)).not.toHaveBeenCalled();
  });

  it("appends when the replaced media is not in the list", () => {
    const { result } = mountPostUpload([makePostMedia({ id: "a" })]);
    act(() => result.current.appendMedia([makePostMedia({ id: "new" })], "gone"));
    expect(result.current.media.map((m) => m.id)).toEqual(["a", "new"]);
  });
});
