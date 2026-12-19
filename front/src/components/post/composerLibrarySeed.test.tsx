/**
 * The Media page's Create post opens the manual composer with the
 * picked library files on its draft — made once, each file copied by the
 * From library route in the order picked — under the picker's rules for the
 * ticked network, the rest named. Judged on the wire (MSW).
 */
import { vi } from "vitest";

vi.setConfig({ testTimeout: 30_000 });
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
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

import { describe, expect, it } from "vitest";
import { http, HttpResponse } from "msw";
import { toast } from "sonner";

import { CreatePostModal } from "@/components/post/CreatePostModal";
import type { MediaAsset } from "@/services/mediaLibrary";
import { backendPost, type WirePost } from "@/test/factories/backend";
import { makeConnector, makeXConnector } from "@/test/factories/connectors";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { screen, waitFor, within } from "@/test/render";

function asset(id: string, extra: Partial<MediaAsset> = {}): MediaAsset {
  return {
    id, url: `https://cdn.test/library/${id}.jpg`, media_type: "image", mime_type: "image/jpeg",
    file_size: 2048, file_name: `${id}.jpg`, alt_text: null, created_at: "2026-11-14T10:00:00Z",
    last_used_at: null, used_in_posts: 0, ...extra,
  };
}

function copiesFrom(postId: string) {
  server.use(
    http.post(api("/api/posts"), async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json(backendPost({ ...body, id: postId } as Partial<WirePost>), { status: 201 });
    }),
    http.post(api(`/api/posts/${postId}/media/from-library`), async ({ request }) => {
      const { asset_id } = (await request.json()) as { asset_id: string };
      return HttpResponse.json({
        id: `m-${asset_id}`, public_url: `https://cdn.test/${asset_id}.jpg`, media_type: "image", mime_type: "image/jpeg",
        file_size: 2048, file_name: `${asset_id}.jpg`, status: "uploaded", position: 0, asset_id,
        uploaded_at: "2026-11-14T10:00:00Z", expires_at: null,
      });
    }),
  );
}

describe("a composer opened with library files", () => {
  it("puts them on one draft in the order picked, and names the one the ticked Bluesky account refuses", async () => {
    const x = makeConnector({ platform: "bluesky", platform_username: "alice.bsky.social" });
    copiesFrom("draft-1");
    const requests = captureRequests();
    renderWith(
      <CreatePostModal open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()}
        initialLibraryAssets={["a5", "a2", "a3", "a1", "a4"].map((id) => asset(id))} />,
      { auth: true, referenceData: true },
    );

    const modal = await screen.findByTestId("composer-modal");
    await waitFor(async () => expect(await requests.matching("/api/posts/draft-1/media/from-library")).toHaveLength(4));
    expect((await requests.matching("/api/posts/draft-1/media/from-library")).map((r) => r.jsonBody))
      .toEqual([{ asset_id: "a5" }, { asset_id: "a2" }, { asset_id: "a3" }, { asset_id: "a1" }]);
    expect((await requests.matching(/\/api\/posts$/)).filter((r) => r.method === "POST")).toHaveLength(1);
    await waitFor(() => expect(within(modal).getAllByTestId("media-item").map((tile) => tile.getAttribute("data-media-id")).filter((id, i, all) => all.indexOf(id) === i))
      .toEqual(["m-a5", "m-a2", "m-a3", "m-a1"]));
    // Bluesky's own media rule names the fifth image, in its words.
    expect(vi.mocked(toast.error).mock.calls).toEqual([["a4.jpg wasn't added: Bluesky supports up to 4 images or 1 video, not mixed media"]]);
  });

  it.each([[6, 5], [2, 2]])("caps library selection using the Mastodon server's %i attachments", async (limit, accepted) => {
    const mastodon = makeConnector({ platform: "mastodon", media_item_limit: limit });
    const postId = `mastodon-${limit}`;
    copiesFrom(postId);
    const requests = captureRequests();
    renderWith(
      <CreatePostModal open onOpenChange={vi.fn()} connectors={[mastodon]} filterConnectionId={null} onPostCreated={vi.fn()}
        initialLibraryAssets={["a1", "a2", "a3", "a4", "a5"].map((id) => asset(id))} />,
      { auth: true, referenceData: true },
    );
    await waitFor(async () => expect(await requests.matching(`/api/posts/${postId}/media/from-library`)).toHaveLength(accepted));
    await waitFor(() => expect(screen.getByTestId("composer-modal")).toHaveTextContent(`${accepted}/${limit}`));
  });

  it("refuses a second video in words and still attaches the rest", async () => {
    const x = makeXConnector({ platform_username: "alice" });
    copiesFrom("draft-2");
    const requests = captureRequests();
    const video = (id: string) => asset(id, { media_type: "video", mime_type: "video/mp4", file_name: `${id}.mp4` });
    renderWith(
      <CreatePostModal open onOpenChange={vi.fn()} connectors={[x, makeXConnector({ platform_username: "bob" })]}
        filterConnectionId={null} onPostCreated={vi.fn()} initialLibraryAssets={[video("v1"), video("v2")]} />,
      { auth: true, referenceData: true },
    );

    await waitFor(async () => expect(await requests.matching("/api/posts/draft-2/media/from-library")).toHaveLength(1));
    expect((await requests.matching("/api/posts/draft-2/media/from-library"))[0].jsonBody).toEqual({ asset_id: "v1" });
    expect(toast.error).toHaveBeenCalledWith("v2.mp4 wasn't added: Only one video per post");
  });
});
