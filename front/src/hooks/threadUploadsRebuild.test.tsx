/**
 * The composer rebuilds its thread editor on a tab switch (All
 * channels ↔ an account) or a rewrite. A file still uploading must land in its
 * part — in the rebuilt editor, or on the composer's parts while none is shown —
 * never only on the server, where part 1's file went out unseen and part 2's
 * stayed unplaced.
 */
import { act, render } from "@testing-library/react";
import { useEffect } from "react";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthContext } from "@/contexts/AuthContext";
import { ApiError } from "@/services/api";
import { deleteMedia, uploadFile } from "@/services/media";
import { backendPostMedia } from "@/test/factories/backend";
import { makeUser } from "@/test/factories/user";
import { pngFile } from "@/test/fakes/files";
import { fireToastAction } from "@/test/fakes/toast";
import { IntlWrapper, makeAuthValue } from "@/test/render/providers";
import { deferred, deferredQueue } from "@/test/support/deferred";
import { useThreadComposer } from "./useThreadComposer";
import { REMOVED_FILE_RETRY_MS, REMOVED_FILE_WAIT_MS, useThreadUploads, type ThreadUploads } from "./media/useThreadUploads";

vi.mock("@/services/media", () => ({
  uploadFile: vi.fn(),
  deleteMedia: vi.fn(async () => {}),
  reorderMedia: vi.fn(async () => []),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const upload = vi.mocked(uploadFile);
const takenOff = vi.mocked(deleteMedia);
const uploaded = (id: string) => backendPostMedia({ id, status: "uploaded" });

const parts = [
  { content: "one", media: [] },
  { segmentId: "seg-2", content: "two", media: [] },
];
/** What a test sets beside the defaults: the editor's parts, its post and what an un-thread does. */
type EditorProps = Partial<Pick<Parameters<typeof useThreadComposer>[0], "initialParts" | "postId" | "ensurePostId" | "onUnthread">>;
/** What the last commit rendered: the shown editor (none on an account's tab) and the composer's uploads. */
const seen: { editor: ReturnType<typeof useThreadComposer> | null; store: ThreadUploads | null } = { editor: null, store: null };

function Editor({ uploads, props }: { uploads: ThreadUploads; props?: EditorProps }) {
  const editor = useThreadComposer({ postId: "post-1", platform: "x", initialParts: parts, uploads, ...props });
  useEffect(() => {
    seen.editor = editor;
    return () => { seen.editor = null; };
  });
  return null;
}

/** The composer: the uploads above an editor keyed by its tab (null: an account's tab, no shared editor). */
function Composer({ tab, onLandedAway, props }: {
  tab: string | null; onLandedAway: (id: string, index: number) => void; props?: EditorProps;
}) {
  const store = useThreadUploads({ onLandedAway: (media, index) => onLandedAway(media.id, index) });
  useEffect(() => { seen.store = store; });
  return tab === null ? null : <Editor key={tab} uploads={store} props={props} />;
}

const mount = (onLandedAway = vi.fn(), props?: EditorProps) => {
  const view = render(
    <IntlWrapper>
      <AuthContext.Provider value={makeAuthValue({ user: makeUser({ plan: "creator" }) })}>
        <Composer tab="shared:0" onLandedAway={onLandedAway} props={props} />
      </AuthContext.Provider>
    </IntlWrapper>,
  );
  const show = (tab: string | null) => view.rerender(
    <IntlWrapper>
      <AuthContext.Provider value={makeAuthValue({ user: makeUser({ plan: "creator" }) })}>
        <Composer tab={tab} onLandedAway={onLandedAway} props={props} />
      </AuthContext.Provider>
    </IntlWrapper>,
  );
  return { show, onLandedAway, unmount: view.unmount };
};

beforeEach(() => {
  upload.mockReset();
  takenOff.mockReset();
  vi.mocked(toast.error).mockClear();
  seen.editor = null;
  seen.store = null;
});

describe("thread uploads across an editor rebuild", () => {
  it("a rebuilt editor shows the uploads still running in their parts and takes the files when they land", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const { show, onLandedAway } = mount();
    const [first, second] = seen.editor!.parts.map((part) => part.key);
    await act(async () => { await seen.editor!.addFiles(first, [pngFile()]); });
    await act(async () => { await seen.editor!.addFiles(second, [pngFile()]); });

    show("shared:1"); // the tab switch's rebuild: a new editor
    const rebuilt = seen.editor!;
    expect(rebuilt.parts.map((part) => part.key)).toEqual([first, second]);
    expect(rebuilt.uploadsByKey[first]).toHaveLength(1);
    expect(rebuilt.uploadsByKey[second]).toHaveLength(1);
    expect(seen.store!.isUploading).toBe(true);

    await act(async () => {
      pending.at(0).resolve(uploaded("on-part-1"));
      pending.at(1).resolve(uploaded("on-part-2"));
    });
    expect(seen.editor!.parts.map((part) => part.media.map((m) => m.id))).toEqual([["on-part-1"], ["on-part-2"]]);
    expect(seen.editor!.toPartInputs().map((part) => part.mediaIds)).toEqual([["on-part-1"], ["on-part-2"]]);
    expect(seen.store!.isUploading).toBe(false);
    expect(onLandedAway).not.toHaveBeenCalled();
    // Part 2 is saved: its file is born on its segment, as before the rebuild.
    expect(upload.mock.calls[1][5]).toEqual({ segmentId: "seg-2" });
  });

  it("a file landing while no editor holds its part goes to the composer with its part's position", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    const { show, onLandedAway } = mount();
    const second = seen.editor!.parts[1].key;
    await act(async () => { await seen.editor!.addFiles(second, [pngFile()]); });

    show(null); // an account's tab: the shared editor is gone
    expect(seen.store!.isUploading).toBe(true); // Save and Schedule still wait for it
    await act(async () => { pending.at(0).resolve(uploaded("landed-away")); });
    expect(onLandedAway).toHaveBeenCalledWith("landed-away", 1);
    expect(seen.store!.isUploading).toBe(false);
  });

  it("Discard stops the uploads of an editor no longer shown", async () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    const signals: AbortSignal[] = [];
    upload.mockImplementation((_post, _file, _progress, _session, signal) => {
      signals.push(signal!);
      return pending.next() as never;
    });
    const { show, onLandedAway } = mount();
    await act(async () => { await seen.editor!.addFiles(seen.editor!.parts[0].key, [pngFile()]); });
    show(null);
    let landed: ReturnType<ThreadUploads["abortUploads"]> = Promise.resolve([]);
    act(() => { landed = seen.store!.abortUploads(); });
    expect(signals.every((signal) => signal.aborted)).toBe(true);
    await act(async () => { pending.at(0).resolve(uploaded("confirmed-before-abort")); });
    expect((await landed).map(({ media }) => media.id)).toEqual(["confirmed-before-abort"]);
    expect(onLandedAway).not.toHaveBeenCalled(); // the caller takes it off
  });
});

// A removed part takes its files with it. A failed one shut Schedule with no tile
// left to retry or remove; one still uploading landed on the last part left.
describe("removing a part with files still on their way", () => {
  const three = [{ content: "one", media: [] }, { content: "two", media: [] }, { content: "three", media: [] }];
  const held = () => {
    const pending = deferredQueue<ReturnType<typeof uploaded>>();
    upload.mockImplementation(() => pending.next() as never);
    return pending;
  };
  const mediaIds = () => seen.editor!.parts.map((part) => part.media.map((m) => m.id));
  /** An un-thread as the composer does it: the thread editor goes, the survivor is a plain post. */
  const mountUnthreading = () => {
    const onUnthread = vi.fn(() => { view.show(null); });
    const view = mount(vi.fn(), { onUnthread });
    return { ...view, onUnthread };
  };

  it("a failed file goes with its part", async () => {
    upload.mockRejectedValue(new Error("down"));
    mount(vi.fn(), { initialParts: three });
    const third = seen.editor!.parts[2].key;
    await act(async () => { await seen.editor!.addFiles(third, [pngFile()]); });
    expect(seen.store!.hasUploadErrors).toBe(true);
    act(() => seen.editor!.removePart(third));
    expect(seen.store!.hasUploadErrors).toBe(false);
    expect(seen.store!.isUploading).toBe(false);
  });

  it("one that lands after its part is gone joins no part and is taken off the post, once", async () => {
    const pending = held();
    mount(vi.fn(), { initialParts: three });
    const third = seen.editor!.parts[2].key;
    await act(async () => { await seen.editor!.addFiles(third, [pngFile()]); });
    act(() => seen.editor!.removePart(third));
    expect(upload.mock.calls[0][4]!.aborted).toBe(true);
    expect(seen.store!.uploadsByKey[third]).toBeUndefined(); // no tile

    await act(async () => { pending.at(0).resolve(uploaded("late")); });
    expect(mediaIds()).toEqual([[], []]);
    expect(takenOff.mock.calls).toEqual([["post-1", "late"]]);
  });

  it("the part left keeps its own upload through an un-thread", async () => {
    const pending = held();
    const { onUnthread, onLandedAway } = mountUnthreading();
    const [first, second] = seen.editor!.parts.map((part) => part.key);
    await act(async () => { await seen.editor!.addFiles(first, [pngFile()]); });
    await act(async () => { await seen.editor!.addFiles(second, [pngFile()]); });
    act(() => seen.editor!.removePart(first));
    expect(onUnthread).toHaveBeenCalledTimes(1);

    await act(async () => { pending.at(0).resolve(uploaded("late")); });
    await act(async () => { pending.at(1).resolve(uploaded("kept")); });
    expect(onLandedAway.mock.calls).toEqual([["kept", 0]]);
    expect(takenOff.mock.calls).toEqual([["post-1", "late"]]);
  });

  it("a finished file that waited behind the removed part's lands on the post the un-thread left", async () => {
    const pending = held();
    const { onLandedAway } = mountUnthreading();
    const [first, second] = seen.editor!.parts.map((part) => part.key);
    await act(async () => { await seen.editor!.addFiles(first, [pngFile()]); });
    await act(async () => { await seen.editor!.addFiles(second, [pngFile()]); });
    await act(async () => { pending.at(1).resolve(uploaded("waited")); });
    expect(mediaIds()).toEqual([[], []]);
    act(() => seen.editor!.removePart(first));
    expect(onLandedAway.mock.calls).toEqual([["waited", 0]]);
  });

  it.each([0, 1])("a thread made again after part %i was removed uploads on both its parts", async (removed) => {
    const pending = held();
    const { show } = mountUnthreading();
    const keys = seen.editor!.parts.map((part) => part.key);
    act(() => seen.editor!.removePart(keys[removed]));
    show("shared:1");
    const again = seen.editor!.parts.map((part) => part.key);
    expect(again[0]).toBe(keys[1 - removed]);
    expect(keys).not.toContain(again[1]);

    await act(async () => { await seen.editor!.addFiles(again[0], [pngFile()]); });
    await act(async () => { await seen.editor!.addFiles(again[1], [pngFile()]); });
    await act(async () => {
      pending.at(0).resolve(uploaded("on-1"));
      pending.at(1).resolve(uploaded("on-2"));
    });
    expect(mediaIds()).toEqual([["on-1"], ["on-2"]]);
    expect(takenOff).not.toHaveBeenCalled();
  });

  it("a part removed while the draft is being made uploads nothing", async () => {
    const draft = deferred<string>();
    mount(vi.fn(), { initialParts: three, postId: null, ensurePostId: () => draft.promise });
    const third = seen.editor!.parts[2].key;
    let adding = Promise.resolve();
    act(() => { adding = seen.editor!.addFiles(third, [pngFile()]); });
    act(() => seen.editor!.removePart(third));
    await act(async () => { draft.resolve("post-1"); await adding; });
    expect(upload).not.toHaveBeenCalled();
    expect(seen.store!.isUploading).toBe(false);
  });

  it.each(["saved", "closed"])("a composer %s at once still takes the removed part's file off the post", async (how) => {
    const pending = held();
    const { unmount } = mount(vi.fn(), { initialParts: three });
    const third = seen.editor!.parts[2].key;
    await act(async () => { await seen.editor!.addFiles(third, [pngFile()]); });
    act(() => {
      seen.editor!.removePart(third);
      if (how === "saved") seen.store!.reset(); // a save resets the composer
    });
    if (how === "closed") unmount();
    await act(async () => { pending.at(0).resolve(uploaded("late")); });
    expect(takenOff.mock.calls).toEqual([["post-1", "late"]]);
  });

  // The composer's Publish now, Schedule, queue and Update all wait on `isUploading`: with the tiles gone, a file the
  // server was still confirming went out with the post, its delete refused or lost with no word.
  describe("the delivery waits until the removed part's files are off the post", () => {
    afterEach(() => vi.useRealTimers());
    const waits = () => seen.store!.isUploading;
    /** A three-part thread whose last part, with a file on its way, was just removed. */
    const removeUploading = async (pending: ReturnType<typeof held>, props?: EditorProps) => {
      const view = mount(vi.fn(), { initialParts: three, ...props });
      const third = seen.editor!.parts[2].key;
      await act(async () => { await seen.editor!.addFiles(third, [pngFile()]); });
      expect(pending.length).toBe(1);
      act(() => seen.editor!.removePart(third));
      return view;
    };

    it("through a confirm still running, then through the file's delete", async () => {
      const pending = held();
      const deleting = deferred<void>();
      takenOff.mockImplementationOnce(() => deleting.promise);
      await removeUploading(pending);
      expect(waits()).toBe(true);
      await act(async () => { pending.at(0).resolve(uploaded("late")); });
      expect(takenOff.mock.calls).toEqual([["post-1", "late"]]);
      expect(waits()).toBe(true);
      await act(async () => { deleting.resolve(); });
      expect(waits()).toBe(false);
      expect(toast.error).not.toHaveBeenCalled();
    });

    it("no longer than a stopped or failed upload takes to end", async () => {
      const pending = held();
      await removeUploading(pending);
      await act(async () => { pending.at(0).reject(new DOMException("Aborted", "AbortError")); });
      expect(waits()).toBe(false);
      expect(takenOff).not.toHaveBeenCalled();
      expect(toast.error).not.toHaveBeenCalled();
    });

    it("for a file that had landed on the part, or waited behind another", async () => {
      const pending = held();
      mount(vi.fn(), { initialParts: three });
      const [first, , third] = seen.editor!.parts.map((part) => part.key);
      await act(async () => { await seen.editor!.addFiles(third, [pngFile()]); });
      await act(async () => { pending.at(0).resolve(uploaded("landed")); });
      await act(async () => { await seen.editor!.addFiles(first, [pngFile()]); });
      await act(async () => { await seen.editor!.addFiles(third, [pngFile()]); });
      await act(async () => { pending.at(2).resolve(uploaded("waited")); });
      const deleting = deferred<void>();
      takenOff.mockImplementation(() => deleting.promise);
      act(() => seen.editor!.removePart(third));
      await act(async () => { pending.at(1).resolve(uploaded("kept")); });
      expect(takenOff.mock.calls.map((call) => call[1]).sort()).toEqual(["landed", "waited"]);
      expect(mediaIds()).toEqual([["kept"], []]);
      expect(waits()).toBe(true);
      await act(async () => { deleting.resolve(); });
      expect(waits()).toBe(false);
    });

    it("a delete that fails is tried once more, then said, and Retry holds the delivery and tries again", async () => {
      vi.useFakeTimers();
      const pending = held();
      takenOff.mockRejectedValue(new ApiError(409, "This post is being published"));
      await removeUploading(pending);
      await act(async () => { pending.at(0).resolve(uploaded("late")); });
      expect(takenOff).toHaveBeenCalledTimes(1);
      expect(waits()).toBe(true);
      expect(toast.error).not.toHaveBeenCalled();
      await act(async () => { await vi.advanceTimersByTimeAsync(REMOVED_FILE_RETRY_MS); });
      expect(takenOff).toHaveBeenCalledTimes(2);
      expect(toast.error).toHaveBeenCalledExactlyOnceWith("Failed to delete media", expect.objectContaining({
        description: "Retry or remove failed media before delivery.", duration: Infinity,
      }));
      expect(waits()).toBe(false);

      const deleting = deferred<void>();
      takenOff.mockImplementation(() => deleting.promise);
      act(() => fireToastAction(vi.mocked(toast.error)));
      expect(waits()).toBe(true);
      await act(async () => { deleting.resolve(); await vi.advanceTimersByTimeAsync(0); });
      expect(takenOff.mock.calls.at(-1)).toEqual(["post-1", "late"]);
      expect(waits()).toBe(false);
      expect(toast.error).toHaveBeenCalledTimes(1);
    });

    it("a file already gone is off the post", async () => {
      const pending = held();
      takenOff.mockRejectedValueOnce(new ApiError(404, "Media not found"));
      await removeUploading(pending);
      await act(async () => { pending.at(0).resolve(uploaded("late")); });
      expect(takenOff).toHaveBeenCalledTimes(1);
      expect(waits()).toBe(false);
      expect(toast.error).not.toHaveBeenCalled();
    });

    it("never for ever: a request with no answer is said after a time limit, and its file still taken off", async () => {
      vi.useFakeTimers();
      const pending = held();
      await removeUploading(pending);
      await act(async () => { await vi.advanceTimersByTimeAsync(REMOVED_FILE_WAIT_MS - 1); });
      expect(waits()).toBe(true);
      await act(async () => { await vi.advanceTimersByTimeAsync(1); });
      expect(waits()).toBe(false);
      expect(toast.error).toHaveBeenCalledTimes(1);
      await act(async () => { pending.at(0).resolve(uploaded("late")); await vi.advanceTimersByTimeAsync(0); });
      expect(takenOff.mock.calls).toEqual([["post-1", "late"]]);
    });

    it("a composer closed and opened on another post does not wait for it", async () => {
      const pending = held();
      await removeUploading(pending);
      act(() => seen.store!.reset());
      expect(waits()).toBe(false);
      await act(async () => { pending.at(0).resolve(uploaded("late")); });
      expect(takenOff.mock.calls).toEqual([["post-1", "late"]]);
    });
  });
});
