/** Observable queue lifetime boundaries shared by the composer adapters. */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthContext } from "@/contexts/AuthContext";
import { uploadFile } from "@/services/media";
import { backendPostMedia } from "@/test/factories/backend";
import { makeUser } from "@/test/factories/user";
import { pngFile } from "@/test/fakes/files";
import { IntlWrapper, makeAuthValue } from "@/test/render/providers";
import { deferredQueue } from "@/test/support/deferred";
import { useMediaUpload } from "./useMediaUpload";

vi.mock("@/services/media", () => ({
  uploadFile: vi.fn(),
  deleteMedia: vi.fn(async () => {}),
  reorderMedia: vi.fn(async () => []),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const upload = vi.mocked(uploadFile);
const uploaded = (id: string) => backendPostMedia({ id, status: "uploaded" });
const wrapper = ({ children }: { children: React.ReactNode }) => (
  <IntlWrapper>
    <AuthContext.Provider value={makeAuthValue({ user: makeUser({ plan: "creator" }) })}>
      {children}
    </AuthContext.Provider>
  </IntlWrapper>
);
const mountPostUpload = () => renderHook(() => useMediaUpload("post-1", []), { wrapper });
beforeEach(() => { upload.mockReset(); });

describe("composer queue lifetime", () => {
  it("canceling queued work prevents its request while active uploads complete", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const { result } = mountPostUpload();
    act(() => result.current.addFiles([pngFile(), pngFile(), pngFile(), pngFile()]));
    const queued = result.current.uploads[3].id;
    act(() => result.current.cancelUpload(queued));
    await act(async () => { pending.at(0).resolve(uploaded("active")); });
    expect(upload).toHaveBeenCalledTimes(3);
    expect(result.current.media.map((item) => item.id)).toEqual(["active"]);
  });

  it("reset drops pending work and late results without exceeding three physical requests", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const { result } = mountPostUpload();
    act(() => result.current.addFiles(Array.from({ length: 5 }, () => pngFile())));
    act(() => {
      result.current.reset();
      result.current.addFiles([pngFile(1000, "new.png")]);
    });
    expect(upload).toHaveBeenCalledTimes(3);
    await act(async () => { pending.at(0).resolve(uploaded("old-0")); });
    expect(upload).toHaveBeenCalledTimes(4);
    expect(upload.mock.calls[3][1].name).toBe("new.png");
    await act(async () => {
      pending.at(1).resolve(uploaded("old-1"));
      pending.at(2).resolve(uploaded("old-2"));
      pending.at(3).resolve(uploaded("new"));
    });
    expect(result.current.media.map((item) => item.id)).toEqual(["new"]);
    expect(result.current.uploads).toEqual([]);
    expect(upload).toHaveBeenCalledTimes(4);
  });

  it("unmount does not start queued requests when old requests settle", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const { result, unmount } = mountPostUpload();
    act(() => result.current.addFiles([pngFile(), pngFile(), pngFile(), pngFile()]));
    unmount();
    await act(async () => {
      pending.at(0).resolve(uploaded("late-0"));
      pending.at(1).resolve(uploaded("late-1"));
      pending.at(2).resolve(uploaded("late-2"));
    });
    expect(upload).toHaveBeenCalledTimes(3);
  });


  it("abortUploads stops queued and in-flight work and settles with what landed anyway", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    const signals: AbortSignal[] = [];
    upload.mockImplementation((_post, _file, _progress, _session, signal) => {
      signals.push(signal!);
      return pending.next() as never;
    });
    const { result } = renderHook(() => useMediaUpload("post-1", []), { wrapper });
    act(() => result.current.addFiles([pngFile(), pngFile(), pngFile(), pngFile()], "expired-1"));
    let landed: ReturnType<typeof result.current.abortUploads> = Promise.resolve([]);
    act(() => { landed = result.current.abortUploads(); });
    expect(signals.every((signal) => signal.aborted)).toBe(true);
    expect(result.current.uploads).toEqual([]);
    await act(async () => {
      pending.at(0).resolve(uploaded("confirmed-before-abort")); // took no abort: it is on the post
      pending.at(1).reject(new DOMException("aborted", "AbortError"));
      pending.at(2).reject(new DOMException("aborted", "AbortError"));
    });
    // The first file was a re-upload: it still names the expired file it stands in for.
    expect((await landed).map(({ media, standsInFor }) => [media.id, standsInFor]))
      .toEqual([["confirmed-before-abort", "expired-1"]]);
    expect(upload).toHaveBeenCalledTimes(3); // the queued fourth never starts
    expect(result.current.media).toEqual([]); // nothing reaches the shown post
  });
});
