/**
 * Media library plan stage 5 — the library where a post is
 * made: From library in the Studio card's thread parts and the Drafts card,
 * Save to library on an attachment the library lacks, the expired tile's ways
 * out (Remove, Re-upload, Restore from library) in the gallery, the composer
 * and a failed Scheduled card, and the picker keeping the composer's rules.
 * Judged on the wire (MSW).
 */
import { afterEach, vi } from "vitest";

vi.setConfig({ testTimeout: 30_000 });
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }));
vi.mock("@/lib/imageProcessing", async () => (await import("@/test/fakes/canvas")).mockProcessImage());
// Re-upload's native file picker answers with the file the test chose.
const chosen = vi.hoisted(() => ({ files: [] as File[] }));
vi.mock("@/components/post/pickReplacementMedia", () => ({
  pickReplacementMedia: (onFiles: (files: File[]) => void) => onFiles(chosen.files),
}));
vi.mock("@/components/PublishTaskProvider", () => ({
  usePublishTask: () => ({
    dispatchPublish: vi.fn(async () => true),
    dispatchBatch: vi.fn(async () => true),
    activeCount: 0,
    activeConnectionIdsByPost: {},
  }),
  PublishTaskProvider: ({ children }: { children: React.ReactNode }) => children,
  PUBLISH_BATCH_FINISHED_EVENT: "postory:publish-batch-finished",
}));

import { http, HttpResponse } from "msw";
import analytics from "@/lib/analytics";
import { toast } from "sonner";

import { CreatePostModal } from "@/components/post/CreatePostModal";
import { MediaGallery } from "@/components/post/MediaGallery";
import { MediaLibraryButton } from "@/components/post/MediaLibraryButton";
import { PostCard } from "@/components/post/PostCard";
import { PostThreadSlot } from "@/components/post/PostThreadSlot";
import { resetPostLabelsCache } from "@/components/labels/usePostLabels";
import { resetPostFailureGroups } from "@/components/post/PostFailureGroupSource";
import { transformPost } from "@/services/posts";
import { backendPost, backendPostMedia } from "@/test/factories/backend";
import { makeXConnector } from "@/test/factories/connectors";
import { makePost, makePostMedia, makeVideoMedia } from "@/test/factories/posts";
import { mp4File } from "@/test/fakes/files";
import { installFakeXhr } from "@/test/fakes/xhr";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { screen, waitFor, within, userEvent } from "@/test/render";
import type { PartInput } from "@/types/post";

const setup = () => userEvent.setup({ delay: null });

function backendMedia(id: string, extra: Record<string, unknown> = {}) {
  return {
    id, public_url: `https://cdn.test/${id}.jpg`, media_type: "image", mime_type: "image/jpeg",
    file_size: 2048, file_name: `${id}.jpg`, status: "uploaded", position: 0,
    uploaded_at: "2026-11-14T10:00:00Z", expires_at: null, ...extra,
  };
}

function libraryAsset(id: string, extra: Record<string, unknown> = {}) {
  return {
    id, url: `https://cdn.test/library/${id}.jpg`, media_type: "image", mime_type: "image/jpeg",
    file_size: 2048, file_name: `${id}.jpg`, alt_text: null, created_at: "2026-11-14T10:00:00Z",
    last_used_at: null, used_in_posts: 0, ...extra,
  };
}

function libraryHolds(...items: ReturnType<typeof libraryAsset>[]) {
  server.use(http.get(api("/api/media-library"), () => HttpResponse.json({
    items, total: items.length,
    usage: { files: items.length, bytes: 2048 * items.length, max_bytes: 200 * 1024 ** 2, over_limit: false },
  })));
}

async function pickFromLibrary(user: ReturnType<typeof setup>, fileName: RegExp, button?: HTMLElement) {
  await user.click(button ?? await screen.findByRole("button", { name: "From library" }));
  const dialog = await screen.findByRole("dialog", { name: "Media library" });
  await user.click(await within(dialog).findByRole("button", { name: fileName }));
  await user.click(within(dialog).getByRole("button", { name: "Add 1 file" }));
}

beforeEach(() => {
  resetPostLabelsCache();
  resetPostFailureGroups([]);
  vi.mocked(toast.error).mockClear();
  vi.mocked(analytics.capture).mockClear();
});

describe("From library where posts are made", () => {
  it("a Studio thread's part 2 gets the file in part 2, on the session's shadow", async () => {
    const user = setup();
    const requests = captureRequests();
    libraryHolds(libraryAsset("a1", { file_name: "beach.jpg" }));
    server.use(http.post(api("/api/posts/shadow-1/media/from-library"), () =>
      HttpResponse.json(backendMedia("m-copy", { asset_id: "a1" }))));
    const handleComposerChange = vi.fn<(parts: PartInput[]) => void>();
    renderWith(
      <PostThreadSlot
        thread={{
          handleComposerChange, setThreadValid: vi.fn(), handleUnthread: vi.fn(), saveThread: vi.fn(),
          handleMediaPickerOpen: vi.fn(), expandThread: vi.fn(),
        } as never}
        composerRef={{ current: null }}
        editing
        composerKey="k"
        postId={null}
        sessionId="studio-1"
        platform="x"
        initialParts={[{ content: "one", media: [] }, { content: "two", media: [] }]}
        previewParts={[]}
        ensurePostId={async () => "shadow-1"}
        alwaysExpanded
        expandable
      />,
      { auth: true },
    );

    const part2 = (await screen.findAllByTestId("thread-part"))[1];
    // Part 2's own Media menu: From library lands on that part.
    await user.click(within(part2).getByTestId("composer-media-menu"));
    await pickFromLibrary(user, /^beach\.jpg/, await screen.findByRole("menuitem", { name: "From library" }));

    await waitFor(() => expect(within(part2).getByTestId("media-item")).toHaveAttribute("data-media-id", "m-copy"));
    const [attach] = await requests.matching("/api/posts/shadow-1/media/from-library");
    expect(attach.url).toContain("session_id=studio-1");
    const parts = handleComposerChange.mock.calls.at(-1)![0];
    expect(parts[0].mediaIds).toEqual([]);
    expect(parts[1].mediaIds).toEqual(["m-copy"]);
    expect(analytics.capture).toHaveBeenCalledWith("library_opened", { surface: "studio_thread" });
    expect(analytics.capture).toHaveBeenCalledWith("library_attach", { surface: "studio_thread", count: 1 });
  });

  it("a Drafts card adds the picked file to its post", async () => {
    const user = setup();
    const requests = captureRequests();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "hello", socialConnectionId: x.id });
    libraryHolds(libraryAsset("a1", { file_name: "beach.jpg" }));
    server.use(http.post(api(`/api/posts/${post.id}/media/from-library`), () =>
      HttpResponse.json(backendMedia("m-copy", { asset_id: "a1" }))));
    renderWith(<PostCard post={post} currentStatus="draft" onPostChange={vi.fn()} connectors={[x]} />, {
      auth: true, referenceData: true,
    });

    await pickFromLibrary(user, /^beach\.jpg/);

    expect(await screen.findByTestId("media-item")).toHaveAttribute("data-media-id", "m-copy");
    const [attach] = await requests.matching(`/api/posts/${post.id}/media/from-library`);
    expect(attach.jsonBody).toEqual({ asset_id: "a1" });
  });
});

describe("the picker keeps the composer's media rules", () => {
  function renderButton(props: Partial<Parameters<typeof MediaLibraryButton>[0]>) {
    return renderWith(
      <MediaLibraryButton postId="p1" ensurePostId={async () => "p1"} freePlaces={3} onAttached={vi.fn()} {...props} />,
      { auth: true },
    );
  }

  it("follows the media type: a video picked for X leaves room for that one file", async () => {
    const user = setup();
    libraryHolds(
      libraryAsset("v1", { file_name: "clip.mp4", media_type: "video", mime_type: "video/mp4" }),
      libraryAsset("a1", { file_name: "beach.jpg" }),
    );
    renderButton({ freePlaces: 10, media: [], platforms: ["x"] });

    await user.click(screen.getByRole("button", { name: "From library" }));
    const dialog = await screen.findByRole("dialog", { name: "Media library" });
    expect(within(dialog).getByText("Pick up to 10")).toBeInTheDocument();
    await user.click(await within(dialog).findByRole("button", { name: /^clip\.mp4/ }));
    expect(within(dialog).getByText("1 of 1 picked")).toBeInTheDocument();
    // A picked tile reads its file, its size, then its pick number ("clip.mp4 2 KB 1").
    await user.click(within(dialog).getByRole("button", { name: /^clip\.mp4.*KB/, pressed: true }));
    await user.click(within(dialog).getByRole("button", { name: /^beach\.jpg/ }));
    expect(within(dialog).getByText("1 of 10 picked")).toBeInTheDocument();
  });

  it("counts the pick against the network's own cap, not the post's 10 places", async () => {
    const user = setup();
    libraryHolds(libraryAsset("a1"));
    renderButton({ freePlaces: 10, media: [makePostMedia()], platforms: ["bluesky"] });

    await user.click(screen.getByRole("button", { name: "From library" }));
    const dialog = await screen.findByRole("dialog", { name: "Media library" });
    expect(within(dialog).getByText("Pick up to 3")).toBeInTheDocument();
  });

  it("refuses a second video: the post already holds one", async () => {
    const user = setup();
    libraryHolds(libraryAsset("v1", { file_name: "clip.mp4", media_type: "video", mime_type: "video/mp4" }));
    renderButton({ media: [makeVideoMedia()] });

    await user.click(screen.getByRole("button", { name: "From library" }));
    const dialog = await screen.findByRole("dialog", { name: "Media library" });
    await user.click(await within(dialog).findByRole("button", { name: /^clip\.mp4/ }));

    expect(toast.error).toHaveBeenCalledWith("Only one video per post");
    expect(within(dialog).getByText("Pick up to 3")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Add" })).toBeDisabled();
  });

  it("refuses a video beside an image for X, and picks it where no network forbids", async () => {
    const user = setup();
    libraryHolds(libraryAsset("v1", { file_name: "clip.mp4", media_type: "video", mime_type: "video/mp4" }));
    const { unmount } = renderButton({ media: [makePostMedia()], platforms: ["x"] });
    await user.click(screen.getByRole("button", { name: "From library" }));
    let dialog = await screen.findByRole("dialog", { name: "Media library" });
    await user.click(await within(dialog).findByRole("button", { name: /^clip\.mp4/ }));
    expect(toast.error).toHaveBeenCalledWith("X supports up to 20 images, 1 GIF, or 1 video, not mixed media");
    unmount();

    renderButton({ media: [makePostMedia()], platforms: ["threads"] });
    await user.click(screen.getByRole("button", { name: "From library" }));
    dialog = await screen.findByRole("dialog", { name: "Media library" });
    await user.click(await within(dialog).findByRole("button", { name: /^clip\.mp4/ }));
    expect(within(dialog).getByText("1 of 3 picked")).toBeInTheDocument();
  });
});

describe("Save to library", () => {
  it("saves an attachment the library lacks, and the button goes", async () => {
    const user = setup();
    const requests = captureRequests();
    server.use(http.post(api("/api/media-library"), () => HttpResponse.json(libraryAsset("a-new"))));
    renderWith(<MediaGallery media={[makeVideoMedia(1000, { id: "m-video" }), makePostMedia({ id: "m-img", assetId: "a1" })]} isEditable onDelete={vi.fn()} />);

    const buttons = screen.getAllByRole("button", { name: "Save to library" });
    expect(buttons).toHaveLength(1);
    await user.click(buttons[0]);

    await waitFor(() => expect(screen.queryByRole("button", { name: "Save to library" })).not.toBeInTheDocument());
    const [save] = await requests.matching("/api/media-library");
    expect(save.jsonBody).toEqual({ media_id: "m-video" });
    expect(analytics.capture).toHaveBeenCalledWith("library_save", { media_type: "video", duplicate: false });
  });

  it("a full library answers with the limit dialog, not an error toast", async () => {
    const user = setup();
    server.use(http.post(api("/api/media-library"), () => HttpResponse.json({
      detail: { code: "media_library_full", message: "Your library is full", metric: "library_bytes", current: 1, limit: 1 },
    }, { status: 429 })));
    renderWith(<MediaGallery media={[makeVideoMedia(1000, { id: "m-video" })]} isEditable onDelete={vi.fn()} />);

    await user.click(screen.getByRole("button", { name: "Save to library" }));

    await waitFor(() => expect(screen.getByRole("button", { name: "Save to library" })).toBeEnabled());
    expect(toast.error).not.toHaveBeenCalled();
  });
});

describe("an expired attachment", () => {
  const expired = makePostMedia({ id: "m-old", status: "removed", assetId: "a1" });

  it("an editable gallery removes it through its delete action", async () => {
    const user = setup();
    const onDelete = vi.fn();
    renderWith(<MediaGallery media={[expired]} isEditable onDelete={onDelete} />);

    await user.click(within(screen.getByTestId("media-expired")).getByRole("button", { name: "Remove" }));

    expect(onDelete).toHaveBeenCalledWith("m-old");
  });

  it("restores from its library file: a copy joins, the expired row goes", async () => {
    const user = setup();
    const requests = captureRequests();
    server.use(http.post(api("/api/posts/p1/media/from-library"), () =>
      HttpResponse.json(backendMedia("m-copy", { asset_id: "a1" }))));
    const onRestored = vi.fn();
    renderWith(<MediaGallery media={[expired]} isEditable restore={{ postId: "p1", onRestored }} />);

    await user.click(screen.getByRole("button", { name: "Restore from library" }));

    await waitFor(() => expect(onRestored).toHaveBeenCalledWith(expect.objectContaining({ id: "m-copy" }), "m-old"));
    const [attach] = await requests.matching("/api/posts/p1/media/from-library");
    expect(attach.jsonBody).toEqual({ asset_id: "a1" });
  });

  it("offers no Restore without a library file, and drops it once the library says the file is gone", async () => {
    const user = setup();
    server.use(http.post(api("/api/posts/p1/media/from-library"), () =>
      HttpResponse.json({ detail: "Media not found" }, { status: 404 })));
    const onRestored = vi.fn();
    const { unmount } = renderWith(<MediaGallery media={[{ ...expired, assetId: undefined }]} isEditable restore={{ postId: "p1", onRestored }} />);
    expect(screen.queryByRole("button", { name: "Restore from library" })).not.toBeInTheDocument();
    unmount();

    renderWith(<MediaGallery media={[expired]} isEditable restore={{ postId: "p1", onRestored }} />);
    await user.click(screen.getByRole("button", { name: "Restore from library" }));

    await waitFor(() => expect(screen.queryByRole("button", { name: "Restore from library" })).not.toBeInTheDocument());
    expect(toast.error).toHaveBeenCalledWith("That file is no longer in your library");
    expect(onRestored).not.toHaveBeenCalled();
  });

  it("the post's own read decides Restore: a linked library file offers it, one deleted since (asset_id null) does not", () => {
    const read = transformPost(backendPost({
      media: [
        backendPostMedia({ id: "m-linked", status: "removed", asset_id: "a1" }),
        backendPostMedia({ id: "m-unlinked", status: "removed", asset_id: null }),
      ],
    }));
    renderWith(<MediaGallery media={read.media} isEditable restore={{ postId: "p1", onRestored: vi.fn() }} />);

    const tiles = screen.getAllByTestId("media-expired");
    const tile = (id: string) => tiles.find((t) => t.getAttribute("data-media-id") === id)!;
    expect(within(tile("m-linked")).getByRole("button", { name: "Restore from library" })).toBeInTheDocument();
    expect(within(tile("m-unlinked")).queryByRole("button", { name: "Restore from library" })).not.toBeInTheDocument();
  });

  // On a saved post the composer's Remove only marks the row;
  // it leaves the post once a save goes through, and Discard keeps it.
  it("the composer offers Restore, Re-upload and Remove, and Remove marks the expired row for the save", async () => {
    const user = setup();
    const requests = captureRequests();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "hello", socialConnectionId: x.id, media: [expired] });
    server.use(http.delete(api(`/api/posts/${post.id}/media/m-old`), () => new HttpResponse(null, { status: 204 })));
    renderWith(
      <CreatePostModal open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()} initialPost={post} initialScheduledPosts={[]} />,
      { auth: true, referenceData: true },
    );

    const tile = await screen.findByTestId("media-expired");
    expect(within(tile).getByRole("button", { name: "Restore from library" })).toBeInTheDocument();
    expect(within(tile).getByRole("button", { name: "Re-upload" })).toBeInTheDocument();
    await user.click(within(tile).getByRole("button", { name: "Remove" }));

    await waitFor(() => expect(screen.queryByTestId("media-expired")).not.toBeInTheDocument());
    expect(await requests.matching(`/api/posts/${post.id}/media/m-old`)).toHaveLength(0);
  });

  it("a Scheduled card (a failed one refused as media_unavailable) shows the tile with its ways out", async () => {
    const user = setup();
    const requests = captureRequests();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "hello", socialConnectionId: x.id, media: [expired] });
    server.use(http.delete(api(`/api/posts/${post.id}/media/m-old`), () => new HttpResponse(null, { status: 204 })));
    renderWith(<PostCard post={post} currentStatus="scheduled" onPostChange={vi.fn()} connectors={[x]} />, {
      auth: true, referenceData: true,
    });

    const tile = await screen.findByTestId("media-expired");
    expect(within(tile).getByRole("button", { name: "Restore from library" })).toBeInTheDocument();
    expect(within(tile).getByRole("button", { name: "Re-upload" })).toBeInTheDocument();
    await user.click(within(tile).getByRole("button", { name: "Remove" }));

    await waitFor(() => expect(screen.queryByTestId("media-expired")).not.toBeInTheDocument());
    expect(await requests.matching(`/api/posts/${post.id}/media/m-old`)).toHaveLength(1);
  });
});

describe("Re-upload over an expired video", () => {
  const expiredVideo = makeVideoMedia(8_000_000, { id: "m-old", status: "removed", assetId: undefined });
  let xhr: ReturnType<typeof installFakeXhr>;
  beforeEach(() => {
    xhr = installFakeXhr();
    chosen.files = [mp4File(8_000_000, "new.mp4")];
  });
  afterEach(() => xhr.restore());

  async function reuploadsTheVideo(postId: string) {
    const user = setup();
    const requests = captureRequests();
    await user.click(within(await screen.findByTestId("media-expired")).getByRole("button", { name: "Re-upload" }));

    await waitFor(async () => expect(await requests.matching(`/api/posts/${postId}/media/upload`)).toHaveLength(1), { timeout: 15_000 });
    expect(await requests.matching(`/api/posts/${postId}/media/m-old`)).toHaveLength(1);
    expect(toast.error).not.toHaveBeenCalled();
  }

  it("a Drafts card uploads the new video in its place", async () => {
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "hello", socialConnectionId: x.id, media: [expiredVideo] });
    server.use(http.delete(api(`/api/posts/${post.id}/media/m-old`), () => new HttpResponse(null, { status: 204 })));
    renderWith(<PostCard post={post} currentStatus="draft" onPostChange={vi.fn()} connectors={[x]} />, {
      auth: true, referenceData: true,
    });

    await reuploadsTheVideo(post.id);
  });

  it("the composer uploads the new video in its place", async () => {
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "hello", socialConnectionId: x.id, media: [expiredVideo] });
    server.use(http.delete(api(`/api/posts/${post.id}/media/m-old`), () => new HttpResponse(null, { status: 204 })));
    renderWith(
      <CreatePostModal open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()} initialPost={post} initialScheduledPosts={[]} />,
      { auth: true, referenceData: true },
    );

    await reuploadsTheVideo(post.id);
  });

  it("a thread part uploads the new video in its place", async () => {
    server.use(http.delete(api("/api/posts/p-thread/media/m-old"), () => new HttpResponse(null, { status: 204 })));
    renderWith(
      <PostThreadSlot
        thread={{
          handleComposerChange: vi.fn(), setThreadValid: vi.fn(), handleUnthread: vi.fn(), saveThread: vi.fn(),
          handleMediaPickerOpen: vi.fn(), expandThread: vi.fn(),
        } as never}
        composerRef={{ current: null }}
        editing
        composerKey="k"
        postId="p-thread"
        platform="x"
        initialParts={[{ content: "one", media: [expiredVideo] }, { content: "two", media: [] }]}
        previewParts={[]}
        alwaysExpanded
        expandable
      />,
      { auth: true },
    );

    await reuploadsTheVideo("p-thread");
  });

  it("the badge on the upload button counts only what the post still holds", async () => {
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "hello", socialConnectionId: x.id, media: [expiredVideo, makePostMedia({ id: "m-live" })] });
    renderWith(<PostCard post={post} currentStatus="draft" onPostChange={vi.fn()} connectors={[x]} />, {
      auth: true, referenceData: true,
    });

    await screen.findByTestId("media-expired");
    expect(screen.getByRole("button", { name: "Add media" })).toHaveTextContent(/^1$/);
  });
});
