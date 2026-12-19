/**
 * Files picked together keep the picked order (ux audit 2, D03): the queue
 * hands finished uploads over in pick order, and the post's saved positions
 * are put right once they have all landed.
 */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthContext } from "@/contexts/AuthContext";
import { getPostMedia, reorderMedia, uploadFile } from "@/services/media";
import { backendPostMedia } from "@/test/factories/backend";
import { makePostMedia } from "@/test/factories/posts";
import { makeUser } from "@/test/factories/user";
import { pngFile } from "@/test/fakes/files";
import { IntlWrapper, makeAuthValue } from "@/test/render/providers";
import { deferredQueue } from "@/test/support/deferred";
import { useMediaUpload } from "./useMediaUpload";
import { useSessionMediaUpload } from "./useSessionMediaUpload";

vi.mock("@/services/media", () => ({
  uploadFile: vi.fn(),
  deleteMedia: vi.fn(async () => {}),
  reorderMedia: vi.fn(),
  getPostMedia: vi.fn(async () => []),
}));
vi.mock("@/services/posts", () => ({ createSessionShadow: vi.fn() }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const upload = vi.mocked(uploadFile);
const reorder = vi.mocked(reorderMedia);
type Wire = ReturnType<typeof backendPostMedia>;
const wrapper = ({ children }: { children: React.ReactNode }) => (
  <IntlWrapper>
    <AuthContext.Provider value={makeAuthValue({ user: makeUser({ plan: "creator" }) })}>
      {children}
    </AuthContext.Provider>
  </IntlWrapper>
);
const mount = () => renderHook(() => useMediaUpload("post-1", []), { wrapper });

beforeEach(() => {
  upload.mockReset();
  reorder.mockReset();
  reorder.mockImplementation(async (_post, ids) => ids.map((id, position) => backendPostMedia({ id, position })));
});

// On a saved post the new order is only shown; the save sends it.
describe("a saved post's reorder", () => {
  it("is held for the save, when the composer defers it", async () => {
    const defer = vi.fn(() => true);
    const initial = [makePostMedia({ id: "a", position: 0 }), makePostMedia({ id: "b", position: 1 })];
    const { result } = renderHook(() => useMediaUpload("post-1", initial, undefined, undefined, undefined, undefined, undefined, defer), { wrapper });
    await act(() => result.current.reorderMedia(["b", "a"]));
    expect(result.current.media.map((m) => m.id)).toEqual(["b", "a"]);
    expect(defer).toHaveBeenCalledTimes(1);
    expect(reorder).not.toHaveBeenCalled();
  });
});

describe("upload order", () => {
  it("a file that finishes first still lands after the file picked before it", async () => {
    const pending = deferredQueue<Wire>();
    upload.mockImplementation(() => pending.next() as never);
    const { result } = mount();
    act(() => result.current.addFiles([pngFile(1000, "one.png"), pngFile(1000, "two.png")]));

    await act(async () => { pending.at(1).resolve(backendPostMedia({ id: "two", position: 1 })); });
    // two waits in its tile, so nothing jumps ahead of one
    expect(result.current.media).toEqual([]);
    expect(result.current.uploads.map((u) => u.file.name)).toEqual(["one.png", "two.png"]);

    await act(async () => { pending.at(0).resolve(backendPostMedia({ id: "one", position: 0 })); });
    expect(result.current.media.map((m) => m.id)).toEqual(["one", "two"]);
    expect(result.current.uploads).toEqual([]);
    expect(reorder).not.toHaveBeenCalled();
  });

  it("saves the picked order when the server numbered the files the other way", async () => {
    const pending = deferredQueue<Wire>();
    upload.mockImplementation(() => pending.next() as never);
    const { result } = mount();
    act(() => result.current.addFiles([pngFile(1000, "one.png"), pngFile(1000, "two.png")]));

    await act(async () => {
      pending.at(1).resolve(backendPostMedia({ id: "two", position: 0 }));
      pending.at(0).resolve(backendPostMedia({ id: "one", position: 1 }));
    });
    expect(result.current.media.map((m) => m.id)).toEqual(["one", "two"]);
    expect(reorder).toHaveBeenCalledTimes(1);
    expect(reorder).toHaveBeenCalledWith("post-1", ["one", "two"], undefined);
    expect(result.current.media.map((m) => m.position)).toEqual([0, 1]);
  });

  it("a failed or canceled earlier file does not hold back the ones after it", async () => {
    const pending = deferredQueue<Wire>();
    upload.mockImplementation(() => pending.next() as never);
    const { result } = mount();
    act(() => result.current.addFiles([pngFile(1000, "a.png"), pngFile(1000, "b.png"), pngFile(1000, "c.png")]));

    await act(async () => { pending.at(2).resolve(backendPostMedia({ id: "c", position: 2 })); });
    await act(async () => { pending.at(1).resolve(backendPostMedia({ id: "b", position: 1 })); });
    expect(result.current.media).toEqual([]);

    // a, in flight, is canceled: b and c land in their order
    act(() => result.current.cancelUpload(result.current.uploads[0].id));
    expect(result.current.media.map((m) => m.id)).toEqual(["b", "c"]);

    act(() => result.current.addFiles([pngFile(1000, "d.png"), pngFile(1000, "e.png")]));
    await act(async () => { pending.at(4).resolve(backendPostMedia({ id: "e", position: 4 })); });
    await act(async () => { pending.at(3).reject(new Error("boom")); });
    expect(result.current.media.map((m) => m.id)).toEqual(["b", "c", "e"]);
    expect(result.current.uploads.map((u) => u.status)).toEqual(["error"]);
  });

  it("the Studio card saves the picked order when the server numbered the files the other way", async () => {
    const pending = deferredQueue<Wire>();
    upload.mockImplementation(() => pending.next() as never);
    const { result } = renderHook(
      () => useSessionMediaUpload("sess-1", "sp-1", "post-9", () => {}),
      { wrapper },
    );
    await act(async () => { await result.current.addFiles([pngFile(1000, "one.png"), pngFile(1000, "two.png")]); });

    await act(async () => {
      pending.at(1).resolve(backendPostMedia({ id: "two", position: 0 }));
      pending.at(0).resolve(backendPostMedia({ id: "one", position: 1 }));
    });
    expect(result.current.media.map((m) => m.id)).toEqual(["one", "two"]);
    expect(reorder).toHaveBeenCalledTimes(1);
    expect(reorder).toHaveBeenCalledWith("post-9", ["one", "two"], "sess-1");
    expect(result.current.media.map((m) => m.position)).toEqual([0, 1]);
  });

  it("the Studio card sends no reorder when the server kept the picked order", async () => {
    const pending = deferredQueue<Wire>();
    upload.mockImplementation(() => pending.next() as never);
    const { result } = renderHook(
      () => useSessionMediaUpload("sess-1", "sp-1", "post-9", () => {}),
      { wrapper },
    );
    await act(async () => { await result.current.addFiles([pngFile(1000, "one.png"), pngFile(1000, "two.png")]); });

    await act(async () => {
      pending.at(0).resolve(backendPostMedia({ id: "one", position: 0 }));
      pending.at(1).resolve(backendPostMedia({ id: "two", position: 1 }));
    });
    expect(result.current.media.map((m) => m.id)).toEqual(["one", "two"]);
    expect(reorder).not.toHaveBeenCalled();
  });
});

describe("the Studio card's media re-read", () => {
  // Edit & Schedule adds media to the card's draft at once and a Discard keeps it;
  // the card re-reads when the modal closes (live: the image showed only after a reload).
  it("reads the post's media again when its reload key changes", async () => {
    const read = vi.mocked(getPostMedia);
    read.mockResolvedValueOnce([]).mockResolvedValueOnce([backendPostMedia({ id: "ai-image" })] as never);
    const { result, rerender } = renderHook(
      ({ key }) => useSessionMediaUpload("sess-1", "sp-1", "post-9", () => {}, key),
      { wrapper, initialProps: { key: 0 } },
    );
    await act(async () => {});
    expect(result.current.media).toEqual([]);

    rerender({ key: 1 });
    await act(async () => {});

    expect(read).toHaveBeenCalledTimes(2);
    expect(result.current.media.map((m) => m.id)).toEqual(["ai-image"]);
  });
});
