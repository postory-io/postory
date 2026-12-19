/**
 * The composer rebuilds its thread editor on a tab switch (All
 * channels ↔ an account) or a rewrite. A file still uploading must land in its
 * part — in the rebuilt editor, or on the composer's parts while none is shown —
 * never only on the server, where part 1's file went out unseen and part 2's
 * stayed unplaced.
 */
import { act, render } from "@testing-library/react";
import { useEffect } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthContext } from "@/contexts/AuthContext";
import { uploadFile } from "@/services/media";
import { backendPostMedia } from "@/test/factories/backend";
import { makeUser } from "@/test/factories/user";
import { pngFile } from "@/test/fakes/files";
import { IntlWrapper, makeAuthValue } from "@/test/render/providers";
import { deferredQueue } from "@/test/support/deferred";
import { useThreadComposer } from "./useThreadComposer";
import { useThreadUploads, type ThreadUploads } from "./media/useThreadUploads";

vi.mock("@/services/media", () => ({
  uploadFile: vi.fn(),
  deleteMedia: vi.fn(async () => {}),
  reorderMedia: vi.fn(async () => []),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const upload = vi.mocked(uploadFile);
const uploaded = (id: string) => backendPostMedia({ id, status: "uploaded" });

const parts = [
  { content: "one", media: [] },
  { segmentId: "seg-2", content: "two", media: [] },
];
/** What the last commit rendered: the shown editor (none on an account's tab) and the composer's uploads. */
const seen: { editor: ReturnType<typeof useThreadComposer> | null; store: ThreadUploads | null } = { editor: null, store: null };

function Editor({ uploads }: { uploads: ThreadUploads }) {
  const editor = useThreadComposer({ postId: "post-1", platform: "x", initialParts: parts, uploads });
  useEffect(() => {
    seen.editor = editor;
    return () => { seen.editor = null; };
  });
  return null;
}

/** The composer: the uploads above an editor keyed by its tab (null: an account's tab, no shared editor). */
function Composer({ tab, onLandedAway }: { tab: string | null; onLandedAway: (id: string, index: number) => void }) {
  const store = useThreadUploads({ onLandedAway: (media, index) => onLandedAway(media.id, index) });
  useEffect(() => { seen.store = store; });
  return tab === null ? null : <Editor key={tab} uploads={store} />;
}

const mount = (onLandedAway = vi.fn()) => {
  const view = render(
    <IntlWrapper>
      <AuthContext.Provider value={makeAuthValue({ user: makeUser({ plan: "creator" }) })}>
        <Composer tab="shared:0" onLandedAway={onLandedAway} />
      </AuthContext.Provider>
    </IntlWrapper>,
  );
  const show = (tab: string | null) => view.rerender(
    <IntlWrapper>
      <AuthContext.Provider value={makeAuthValue({ user: makeUser({ plan: "creator" }) })}>
        <Composer tab={tab} onLandedAway={onLandedAway} />
      </AuthContext.Provider>
    </IntlWrapper>,
  );
  return { show, onLandedAway };
};

beforeEach(() => {
  upload.mockReset();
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
