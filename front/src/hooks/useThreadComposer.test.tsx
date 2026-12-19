/**
 * Thread part editing — the structural half of the composer (the upload half is
 * covered end-to-end in `threadComposerMedia.integration.test.tsx`).
 *
 * The dangerous operation here is `removePart`: it both DELETES media from R2
 * and un-threads. Getting the branches wrong either orphans files in storage or
 * silently destroys media the user still has on screen, and neither is
 * recoverable.
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { deleteMedia as apiDeleteMedia, uploadFile } from "@/services/media";
import { makePostMedia, makeVideoMedia } from "@/test/factories/posts";
import { mp4File, pdfFile, pngFile } from "@/test/fakes/files";
import { IntlWrapper, makeAuthValue } from "@/test/render/providers";
import { AuthContext } from "@/contexts/AuthContext";
import type { PostMedia } from "@/types/post";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";

import { maxMediaPerPart, useThreadComposer, type InitialPart } from "./useThreadComposer";

vi.mock("@/services/media", () => ({
  uploadFile: vi.fn(),
  deleteMedia: vi.fn(async () => {}),
  reorderMedia: vi.fn(async () => []),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const del = vi.mocked(apiDeleteMedia);

function part(content: string, media: PostMedia[] = [], segmentId?: string): InitialPart {
  return { content, media, ...(segmentId ? { segmentId } : {}) };
}

function mount(opts: {
  initialParts: InitialPart[];
  postId?: string | null;
  platform?: string | null;
  sessionId?: string;
  onUnthread?: (survivor: unknown) => void;
  ensurePostId?: () => Promise<string>;
  maxVideos?: number;
  deferMediaRemoval?: (mediaId: string) => boolean;
  deferMediaReorder?: () => boolean;
  mediaEditable?: boolean;
}) {
  return renderHook(
    () =>
      useThreadComposer({
        postId: opts.postId === undefined ? "post-1" : opts.postId,
        platform: opts.platform ?? "x",
        sessionId: opts.sessionId,
        initialParts: opts.initialParts,
        onUnthread: opts.onUnthread,
        ensurePostId: opts.ensurePostId,
        maxVideos: opts.maxVideos,
        deferMediaRemoval: opts.deferMediaRemoval,
        deferMediaReorder: opts.deferMediaReorder,
        mediaEditable: opts.mediaEditable,
      }),
    {
      wrapper: ({ children }) => (
        <IntlWrapper><AuthContext.Provider value={makeAuthValue({})}>{children}</AuthContext.Provider></IntlWrapper>
      ),
    },
  );
}

beforeEach(() => {
  del.mockResolvedValue(undefined as never);
});

describe("maxMediaPerPart", () => {
  afterEach(() => setNetworksCatalog(networksCatalog()));

  // The catalog's max_items_per_part: an Instagram carousel's 20; LinkedIn's 20.
  it.each([
    ["instagram", 20],
    ["facebook", 10],
    ["threads", 20],
    ["x", 20],
    ["bluesky", 4],
    ["linkedin", 20],
    [null, 4],
    [undefined, 4],
  ])("%s allows %i per part", (platform, expected) => {
    setNetworksCatalog(networksCatalog());
    expect(maxMediaPerPart(platform)).toBe(expected);
  });

  it.each([
    ["threads", 10],
    ["instagram", 4],
    ["x", 4],
  ])("before the catalog arrives, %s allows %i per part", (platform, expected) => {
    setNetworksCatalog(null);
    expect(maxMediaPerPart(platform)).toBe(expected);
  });
});

describe("initial state", () => {
  it("always offers one empty part to type into", () => {
    const { result } = mount({ initialParts: [] });

    expect(result.current.parts).toHaveLength(1);
    expect(result.current.parts[0].content).toBe("");
    expect(result.current.parts[0].key).toBeTruthy();
  });

  it("gives every part a distinct key so React never reuses a row", () => {
    const { result } = mount({ initialParts: [part("one"), part("two")] });

    const [a, b] = result.current.parts;
    expect(a.key).not.toBe(b.key);
  });
});

describe("removePart", () => {
  it("defers Studio part-media deletion until the leased session save", () => {
    const { result } = mount({
      sessionId: "studio-session",
      initialParts: [part("one"), part("two", [makePostMedia({ id: "m1" })]), part("three")],
    });

    act(() => result.current.removePart(result.current.parts[1].key));

    expect(result.current.parts.map((item) => item.content)).toEqual(["one", "three"]);
    expect(del).not.toHaveBeenCalled();
  });

  it("un-threads the last part WITH its media instead of deleting anything", () => {
    // This is the data-loss case: the user removed the second part, not the
    // first one's images.
    const media = makePostMedia({ id: "m1" });
    const onUnthread = vi.fn();
    const { result } = mount({ initialParts: [part("only", [media])], onUnthread });

    act(() => result.current.removePart(result.current.parts[0].key));

    expect(onUnthread).toHaveBeenCalledWith({ content: "only", mediaIds: ["m1"] });
    expect(del).not.toHaveBeenCalled();
  });

  it("hands the SURVIVOR (media included) back when a two-part thread collapses", () => {
    const survivorMedia = makePostMedia({ id: "keep-me" });
    const onUnthread = vi.fn();
    const { result } = mount({
      initialParts: [part("first", [survivorMedia]), part("second", [makePostMedia({ id: "gone" })])],
      onUnthread,
    });

    act(() => result.current.removePart(result.current.parts[1].key));

    expect(onUnthread).toHaveBeenCalledWith({ content: "first", mediaIds: ["keep-me"] });
    expect(del).toHaveBeenCalledWith("post-1", "gone");
  });

  it("deletes every media item on a discarded middle part, and keeps the order", () => {
    // Skipping this orphans the R2 objects forever — nothing else cleans them up.
    const onUnthread = vi.fn();
    const { result } = mount({
      initialParts: [
        part("one"),
        part("two", [makePostMedia({ id: "m1" }), makePostMedia({ id: "m2" })]),
        part("three"),
      ],
      onUnthread,
    });

    act(() => result.current.removePart(result.current.parts[1].key));

    expect(del.mock.calls.map((c) => c[1])).toEqual(["m1", "m2"]);
    expect(result.current.parts.map((p) => p.content)).toEqual(["one", "three"]);
    expect(onUnthread).not.toHaveBeenCalled();
  });

  it("attempts no delete before the post exists", () => {
    const onUnthread = vi.fn();
    const { result } = mount({
      postId: null,
      initialParts: [
        part("one"),
        part("two", [makePostMedia({ id: "m1" })]),
        part("three"),
      ],
      onUnthread,
    });

    act(() => result.current.removePart(result.current.parts[1].key));

    expect(del).not.toHaveBeenCalled();
    expect(result.current.parts).toHaveLength(2);
  });

  // A channel's own version shows the SHARED parts' media; it moves and removes text alone.
  describe("media shared by position (mediaEditable false)", () => {
    const shared = () => [part("one", [makePostMedia({ id: "m1" })]), part("two", [makePostMedia({ id: "m2" })]), part("three")];
    const ids = (parts: { media: PostMedia[] }[]) => parts.map((p) => p.media.map((m) => m.id));

    it("a removed part deletes no file, and the files stay with their positions", () => {
      const deferMediaRemoval = vi.fn(() => false);
      const { result } = mount({ initialParts: shared(), mediaEditable: false, deferMediaRemoval });
      act(() => result.current.removePart(result.current.parts[0].key));
      expect(del).not.toHaveBeenCalled();
      expect(deferMediaRemoval).not.toHaveBeenCalled();
      expect(result.current.parts.map((p) => p.content)).toEqual(["two", "three"]);
      expect(ids(result.current.parts)).toEqual([["m1"], ["m2"]]);
    });

    it("a move swaps the text only", () => {
      const { result } = mount({ initialParts: shared(), mediaEditable: false });
      act(() => result.current.movePart(result.current.parts[0].key, 1));
      expect(result.current.parts.map((p) => p.content)).toEqual(["two", "one", "three"]);
      expect(ids(result.current.parts)).toEqual([["m1"], ["m2"], []]);
    });

    it("cut to one part with nothing to un-thread into, it stays as that one part", () => {
      const { result } = mount({ initialParts: shared().slice(0, 2), mediaEditable: false });
      act(() => result.current.removePart(result.current.parts[1].key));
      expect(result.current.parts.map((p) => p.content)).toEqual(["one"]);
      expect(ids(result.current.parts)).toEqual([["m1"]]);
      expect(del).not.toHaveBeenCalled();
    });
  });

  it("ignores a key that is not in the thread", () => {
    const { result } = mount({ initialParts: [part("one"), part("two")] });

    act(() => result.current.removePart("no-such-key"));

    expect(result.current.parts).toHaveLength(2);
    expect(del).not.toHaveBeenCalled();
  });
});

// A saved post's file taken off in the editor stays on the post
// until the save; Discard then leaves the post exactly as saved.
describe("deferMediaRemoval — a saved post's files leave only on save", () => {
  const saved = new Set(["m1", "m3"]);
  // Made per test: the config's mockReset clears a shared mock's implementation.
  const savedOnly = () => vi.fn((id: string) => saved.has(id));

  it("a removed part's saved file is only marked; one this opening added goes at once", () => {
    const defer = savedOnly();
    const { result } = mount({
      initialParts: [
        part("one"),
        part("two", [makePostMedia({ id: "m1" }), makePostMedia({ id: "m2" })], "seg-2"),
        part("three"),
      ],
      deferMediaRemoval: defer,
    });

    act(() => result.current.removePart(result.current.parts[1].key));

    expect(defer.mock.calls.map((c) => c[0])).toEqual(["m1", "m2"]);
    expect(del.mock.calls.map((c) => c[1])).toEqual(["m2"]);
    expect(result.current.parts.map((p) => p.content)).toEqual(["one", "three"]);
  });

  it("× on a saved file takes it off the part without a request; a stand-in's old file goes at once", async () => {
    const defer = savedOnly();
    const { result } = mount({
      initialParts: [part("one", [makePostMedia({ id: "m3" }), makePostMedia({ id: "m4" })]), part("two")],
      deferMediaRemoval: defer,
    });

    await act(() => result.current.deleteMedia(result.current.parts[0].key, "m3"));
    expect(del).not.toHaveBeenCalled();
    expect(result.current.parts[0].media.map((m) => m.id)).toEqual(["m4"]);
    expect(result.current.toPartInputs()[0].mediaIds).toEqual(["m4"]);

    await act(() => result.current.deleteMedia(result.current.parts[0].key, "m4", true));
    expect(del.mock.calls.map((c) => c[1])).toEqual(["m4"]);
  });
});

// A saved thread's new file order is only shown; the parts'
// save sends it (each part's media_ids), so Discard keeps the saved order.
describe("deferMediaReorder", () => {
  it("reorders the part without a request on a saved post, and sends it otherwise", async () => {
    const reorder = vi.mocked((await import("@/services/media")).reorderMedia);
    reorder.mockClear();
    const initialParts = [part("one", [makePostMedia({ id: "a" }), makePostMedia({ id: "b" })]), part("two")];
    const saved = mount({ initialParts, deferMediaReorder: () => true });
    await act(() => saved.result.current.reorderMedia(saved.result.current.parts[0].key, ["b", "a"]));
    expect(reorder).not.toHaveBeenCalled();
    expect(saved.result.current.toPartInputs()[0].mediaIds).toEqual(["b", "a"]);

    const fresh = mount({ initialParts, deferMediaReorder: () => false });
    await act(() => fresh.result.current.reorderMedia(fresh.result.current.parts[0].key, ["b", "a"]));
    expect(reorder).toHaveBeenCalledWith("post-1", ["b", "a"], undefined);
  });
});

describe("movePart", () => {
  it("refuses to move the first part up or the last part down", () => {
    const { result } = mount({ initialParts: [part("one"), part("two")] });
    const before = result.current.parts;

    act(() => result.current.movePart(before[0].key, -1));
    act(() => result.current.movePart(before[1].key, 1));

    expect(result.current.parts).toBe(before);
  });

  it("swaps two neighbours without re-keying either of them", () => {
    // A changed key remounts the textarea and drops focus mid-edit.
    const { result } = mount({ initialParts: [part("one"), part("two"), part("three")] });
    const [a, b] = result.current.parts;

    act(() => result.current.movePart(b.key, -1));

    expect(result.current.parts.map((p) => p.content)).toEqual(["two", "one", "three"]);
    expect(result.current.parts[0].key).toBe(b.key);
    expect(result.current.parts[1].key).toBe(a.key);
  });
});

describe("toPartInputs", () => {
  it("carries an id only for parts that already exist server-side, and trims text", () => {
    // A stray `id` on a new part makes the backend update a segment that is not
    // this one; a missing id on an existing part duplicates it.
    const { result } = mount({
      initialParts: [part("  saved  ", [], "seg-1"), part(" brand new ")],
    });

    expect(result.current.toPartInputs()).toEqual([
      { id: "seg-1", content: "saved", mediaIds: [] },
      { content: "brand new", mediaIds: [] },
    ]);
  });
});

describe("isValid", () => {
  it("accepts a media-only part but rejects an empty one", () => {
    const { result, rerender } = renderHook(
      ({ parts }) =>
        useThreadComposer({ postId: "post-1", platform: "x", initialParts: parts }),
      {
        initialProps: {
          parts: [part("text"), part("", [makePostMedia()]), part("   ")],
        },
        wrapper: ({ children }) => (
          <IntlWrapper>
            <AuthContext.Provider value={makeAuthValue({})}>{children}</AuthContext.Provider>
          </IntlWrapper>
        ),
      },
    );

    expect(result.current.isValid).toBe(false);

    act(() => result.current.setContent(result.current.parts[2].key, "now filled"));
    rerender({ parts: [part("text"), part("", [makePostMedia()]), part("   ")] });

    expect(result.current.isValid).toBe(true);
  });
});

// The per-part file-rule toasts read the user's locale.
describe("addFiles toasts", () => {
  // Bluesky: four a part (X takes 20 since 2026-12-13).
  const platform = "bluesky";
  const full = () => [part("a", [1, 2, 3, 4].map((i) => makePostMedia({ id: `m${i}` })))];

  it("keep their English copy in en", async () => {
    const { toast } = await import("sonner");
    const { result } = mount({ platform, initialParts: full() });
    await act(async () => {
      await result.current.addFiles(result.current.parts[0].key, [pngFile()]);
    });
    expect(toast.error).toHaveBeenCalledWith("Media limit reached for this part");
  });

  it("refuses an unsupported type and a second video, and says how many more fit", async () => {
    const { toast } = await import("sonner");
    // The accepted files stay mid-upload; this test is about the refusals.
    vi.mocked(uploadFile).mockReturnValue(new Promise(() => {}) as never);
    const { result } = mount({
      platform,
      initialParts: [part("a", [makePostMedia({ id: "m1" })])],
    });
    await act(async () => {
      await result.current.addFiles(result.current.parts[0].key, [
        pdfFile(),
        mp4File(),
        mp4File(8_000_000, "b.mp4"),
        pngFile(),
      ]);
    });
    expect(toast.warning).toHaveBeenCalledWith("1 file wasn't added: only 3 more fit this part.");
    expect(toast.error).toHaveBeenCalledWith("Unsupported file type: doc.pdf");
    expect(toast.error).toHaveBeenCalledWith("Only one video per post");
  });

  it("A retried upload takes a free slot or waits for one, as a new file would", async () => {
    const { toast } = await import("sonner");
    vi.mocked(uploadFile).mockReset();
    vi.mocked(uploadFile).mockReturnValue(new Promise(() => {}) as never);
    let failStart = true;
    const { result } = mount({
      platform,
      initialParts: [part("a", [1, 2, 3].map((i) => makePostMedia({ id: `m${i}` })))],
      postId: null,
      ensurePostId: async () => {
        if (failStart) throw new Error("POST /api/posts → 500: {}");
        return "post-1";
      },
    });
    const key = result.current.parts[0].key;
    await act(async () => {
      await result.current.addFiles(key, [pngFile(120_000, "failed.png")]);
    });
    const failed = result.current.uploadsByKey[key][0];
    expect(failed.status).toBe("error");
    // The fourth slot goes to another image while the failed one waits.
    failStart = false;
    await act(async () => {
      await result.current.addFiles(key, [pngFile(120_000, "fourth.png")]);
    });
    vi.mocked(toast.error).mockClear();
    await act(async () => {
      await result.current.retryUpload(key, failed.id);
    });
    expect(toast.error).toHaveBeenCalledWith("Media limit reached for this part");
    expect(result.current.uploadsByKey[key].find((upload) => upload.id === failed.id)?.status).toBe("error");
    expect(vi.mocked(uploadFile).mock.calls.length).toBeLessThanOrEqual(1);
  });

  it("a failed post creation says so on the tile and in the toast", async () => {
    const { toast } = await import("sonner");
    const { result } = mount({
      initialParts: [part("a")],
      postId: null,
      ensurePostId: async () => { throw new Error("POST /api/posts → 500: {}"); },
    });
    const key = result.current.parts[0].key;
    await act(async () => {
      await result.current.addFiles(key, [pngFile()]);
    });
    expect(result.current.uploadsByKey[key][0].error).toBe("Couldn't start upload");
    expect(toast.error).toHaveBeenCalledWith("Couldn't start media upload");
  });
});

// A part takes as many videos as the composer's networks do
// (an Instagram carousel in part 1), the held ones counted, as useMediaUpload.
describe("addFiles — the networks' video cap", () => {
  it("takes a second video where the cap allows it, counting the held one", async () => {
    const { toast } = await import("sonner");
    vi.mocked(uploadFile).mockReset();
    vi.mocked(uploadFile).mockReturnValue(new Promise(() => {}) as never);
    const { result } = mount({
      initialParts: [part("a", [makeVideoMedia(8_000_000, { id: "v1" })])],
      platform: "instagram",
      maxVideos: 3,
    });
    const key = result.current.parts[0].key;
    // One held + two more = the cap of 3; the third new video is refused.
    await act(async () => {
      await result.current.addFiles(key, [mp4File(8_000_000, "b.mp4"), mp4File(8_000_000, "c.mp4"), mp4File(8_000_000, "d.mp4")]);
    });
    expect(result.current.uploadsByKey[key].map((upload) => upload.file.name)).toEqual(["b.mp4", "c.mp4"]);
    expect(toast.error).toHaveBeenCalledWith("Maximum 3 videos per post");
  });

  it("keeps one video per part by default", async () => {
    const { toast } = await import("sonner");
    vi.mocked(uploadFile).mockReset();
    vi.mocked(uploadFile).mockReturnValue(new Promise(() => {}) as never);
    const { result } = mount({ initialParts: [part("a", [makeVideoMedia(8_000_000, { id: "v1" })])] });
    const key = result.current.parts[0].key;
    await act(async () => {
      await result.current.addFiles(key, [mp4File(8_000_000, "b.mp4")]);
    });
    expect(result.current.uploadsByKey[key] ?? []).toEqual([]);
    expect(toast.error).toHaveBeenCalledWith("Only one video per post");
  });
});

describe("appendMedia with a replaced media (an AI image edit)", () => {
  it("puts the new image in the old one's slot and drops the old one", () => {
    const a = makePostMedia({ id: "a", position: 0 });
    const old = makePostMedia({ id: "old", position: 1 });
    const c = makePostMedia({ id: "c", position: 2 });
    const { result } = mount({ initialParts: [part("one", [a, old, c])] });
    const key = result.current.parts[0].key;
    act(() => result.current.appendMedia(key, [makePostMedia({ id: "new", position: 3 })], "old"));
    expect(result.current.parts[0].media.map((m) => [m.id, m.position])).toEqual([["a", 0], ["new", 1], ["c", 2]]);
    expect(del).not.toHaveBeenCalled();
  });

  it("replaces in the part that holds the old one; no replaced id still appends", () => {
    const { result } = mount({
      initialParts: [part("one", [makePostMedia({ id: "x" })]), part("two", [makePostMedia({ id: "old" })])],
    });
    const [first, second] = result.current.parts.map((p) => p.key);
    act(() => result.current.appendMedia(first, [makePostMedia({ id: "new" })], "old"));
    expect(result.current.parts.map((p) => p.media.map((m) => m.id))).toEqual([["x"], ["new"]]);
    act(() => result.current.appendMedia(second, [makePostMedia({ id: "more" })], null));
    expect(result.current.parts[1].media.map((m) => m.id)).toEqual(["new", "more"]);
  });
});

// A file is born on its part, so nothing reads a later part's
// file as part 1 before the save (a reload, a Discard in edit mode).
describe("placementFor — where a new file lands", () => {
  it("the post's own part: part 1; a saved part: its segment; a new part: unplaced", () => {
    const { result } = mount({ initialParts: [part("a"), part("b", [], "seg-2")] });
    act(() => result.current.addPart());
    const [first, saved, fresh] = result.current.parts.map((p) => p.key);
    expect(result.current.placementFor(first)).toBeUndefined();
    expect(result.current.placementFor(saved)).toEqual({ segmentId: "seg-2" });
    expect(result.current.placementFor(fresh)).toEqual({ unplaced: true });
  });

  it("follows the part, not its slot: a new part moved first is still unplaced", () => {
    const { result } = mount({ initialParts: [part("a"), part("b")] });
    const [first, second] = result.current.parts.map((p) => p.key);
    act(() => result.current.movePart(second, -1));
    expect(result.current.placementFor(second)).toEqual({ unplaced: true });
    expect(result.current.placementFor(first)).toBeUndefined();
  });

  it("sends the placement with the upload", async () => {
    vi.mocked(uploadFile).mockReset();
    vi.mocked(uploadFile).mockReturnValue(new Promise(() => {}) as never);
    const { result } = mount({ initialParts: [part("a"), part("b")] });
    const second = result.current.parts[1].key;
    await act(async () => {
      await result.current.addFiles(second, [pngFile()]);
    });
    await vi.waitFor(() => expect(uploadFile).toHaveBeenCalled());
    expect(vi.mocked(uploadFile).mock.calls[0][5]).toEqual({ unplaced: true });
  });

  it("leaves a Studio session's uploads as they were", () => {
    const { result } = mount({ initialParts: [part("a"), part("b", [], "seg-2")], sessionId: "s1" });
    expect(result.current.placementFor(result.current.parts[1].key)).toBeUndefined();
  });
});
