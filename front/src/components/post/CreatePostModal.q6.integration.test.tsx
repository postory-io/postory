/**
 * The S3 pieces mounted in the composer, judged on the wire: a file
 * from the media library joins the post, an image's alt text is saved and its
 * badge fills, @-mentions insert in a single post and in a thread part, a
 * repeat is set and cleared (with X's duplicate note), and a tag goes on.
 */
import { vi } from "vitest";

vi.setConfig({ testTimeout: 30_000 });
// The composer reads its post's rows itself (useComposerPlanRows): here they are
// the rows each test opens it with.
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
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

import { http, HttpResponse } from "msw";

import { CreatePostModal } from "@/components/post/CreatePostModal";
import { resetPostLabelsCache } from "@/components/labels/usePostLabels";
import { expiredConnector, makeBlueskyConnector, makeThreadsConnector, makeXConnector } from "@/test/factories/connectors";
import { backendPost } from "@/test/factories/backend";
import { makePost, makePostMedia, makePostSegment } from "@/test/factories/posts";
import { makeScheduledPost } from "@/test/factories/scheduling";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { act, fireEvent, screen, waitFor, within, userEvent } from "@/test/render";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";
import { listPostRows } from "@/services/scheduled-posts";
import { hintOf } from "@/test/support/hint";
import { toast } from "sonner";

function openModal(connectors: ConnectorResponse[], initialPost?: Post, rows: ScheduledPost[] = [], initialPublishNow = false) {
  vi.mocked(listPostRows).mockResolvedValue([...rows]);
  return renderWith(
    <CreatePostModal
      open
      initialPublishNow={initialPublishNow}
      onOpenChange={vi.fn()}
      connectors={connectors}
      filterConnectionId={null}
      onPostCreated={vi.fn()}
      initialPost={initialPost}
      initialScheduledPosts={initialPost ? rows : undefined}
    />,
    { auth: true, referenceData: true },
  );
}

/** The composer's own read of the post's rows (useComposerPlanRows) has landed. */
const planRead = () => act(async () => {});
const setup = () => userEvent.setup({ delay: null });
const X_DUPLICATE = "X may refuse a copy that repeats a recent post word for word.";

function backendMedia(id: string, extra: Record<string, unknown> = {}) {
  return {
    id, public_url: `https://cdn.test/${id}.jpg`, media_type: "image", mime_type: "image/jpeg",
    file_size: 2048, file_name: `${id}.jpg`, status: "uploaded", position: 0,
    uploaded_at: "2026-11-14T10:00:00Z", expires_at: null, ...extra,
  };
}

beforeEach(() => resetPostLabelsCache());

describe("the media library and alt text", () => {
  it("a file picked in the library joins the post's media", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "hello", socialConnectionId: x.id });
    const requests = captureRequests();
    server.use(
      http.get(api("/api/media-library"), () => HttpResponse.json({
        items: [{
          id: "a1", url: "https://cdn.test/library/a1.jpg", media_type: "image", mime_type: "image/jpeg",
          file_size: 2048, file_name: "beach.jpg", alt_text: "A beach", created_at: "2026-11-14T10:00:00Z",
          last_used_at: null, used_in_posts: 0,
        }],
        total: 1,
        usage: { files: 1, bytes: 2048, max_files: 500, max_bytes: 5 * 1024 ** 3 },
      })),
      http.post(api(`/api/posts/${post.id}/media/from-library`), () =>
        HttpResponse.json(backendMedia("m-copy", { alt_text: "A beach", asset_id: "a1" }))),
    );
    openModal([x], post);

    // From library is in the post card's Media menu.
    await user.click(await screen.findByTestId("composer-media-menu"));
    await user.click(await screen.findByRole("menuitem", { name: "From library" }));
    const dialog = await screen.findByRole("dialog", { name: "Media library" });
    await user.click(await within(dialog).findByRole("button", { name: /^A beach/ }));
    await user.click(within(dialog).getByRole("button", { name: "Add 1 file" }));

    // The preview beside the editor shows it too: judge the editor's own.
    const item = await within(screen.getByTestId("composer-editor-pane")).findByTestId("media-item");
    expect(item).toHaveAttribute("data-media-id", "m-copy");
    // The copy kept the library file's alt: its badge is filled.
    expect(within(item).getByTestId("media-alt-badge")).toHaveAttribute("data-filled", "true");
    const [attach] = await requests.matching(`/api/posts/${post.id}/media/from-library`);
    expect(attach.jsonBody).toMatchObject({ asset_id: "a1" });
  });

  it("the preview's empty frame opens the Media menu, from a channel's own tab too", async () => {
    const user = setup();
    const insta = makeXConnector({ id: "ig1", platform: "instagram", platform_username: "alice" });
    const x = makeXConnector({ id: "x1", platform_username: "bob" });
    openModal([insta, x]);
    for (const channel of await screen.findAllByTestId("composer-channel")) await user.click(channel);
    await user.click(await screen.findByRole("button", { name: /^Preview for .* on Instagram/ }));
    await user.click(await screen.findByRole("button", { name: "Add a photo or video" }));
    expect(await screen.findByRole("menuitem", { name: "Upload media" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "From library" })).toBeInTheDocument();
  });

  it("text typed after a file made the draft is saved into it, while it is still that draft", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const draft = { ...backendPost({ id: "d1", content: " " }), edit_version: "v1" };
    const requests = captureRequests();
    server.use(
      http.get(api("/api/media-library"), () => HttpResponse.json({
        items: [{
          id: "a1", url: "https://cdn.test/library/a1.jpg", media_type: "image", mime_type: "image/jpeg",
          file_size: 2048, file_name: "beach.jpg", alt_text: "A beach", created_at: "2026-11-14T10:00:00Z",
          last_used_at: null, used_in_posts: 0,
        }],
        total: 1, usage: { files: 1, bytes: 2048, max_files: 500, max_bytes: 5 * 1024 ** 3 },
      })),
      http.post(api("/api/posts"), () => HttpResponse.json(draft)),
      http.post(api("/api/posts/d1/media/from-library"), () => HttpResponse.json(backendMedia("m-copy", { asset_id: "a1" }))),
      http.put(api("/api/posts/d1"), () => HttpResponse.json({ ...draft, edit_version: "v2" })),
      http.delete(api("/api/posts/d1"), () => new HttpResponse(null, { status: 204 })),
    );
    openModal([x]);
    await user.click(await screen.findByTestId("composer-media-menu"));
    await user.click(await screen.findByRole("menuitem", { name: "From library" }));
    const dialog = await screen.findByRole("dialog", { name: "Media library" });
    await user.click(await within(dialog).findByRole("button", { name: /^A beach/ }));
    await user.click(within(dialog).getByRole("button", { name: "Add 1 file" }));
    await within(screen.getByTestId("composer-editor-pane")).findByTestId("media-item");

    const puts = async () => (await requests.matching("/api/posts/d1")).filter((r) => r.method === "PUT").map((r) => r.jsonBody);
    fireEvent.change(screen.getByPlaceholderText("Write your post..."), { target: { value: "typed after the photo" } });
    await waitFor(async () => expect(await puts()).toHaveLength(1), { timeout: 5000 });
    expect((await puts())[0]).toMatchObject({
      content: "typed after the photo", expect_status: "draft", expect_edit_version: "v1",
    });
    expect(screen.getByTestId("composer-close")).toBeEnabled();
  });

  it("alt text saved from the badge fills it", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const image = makePostMedia({ id: "m1", mediaType: "image" });
    const post = makePost({ content: "hello", socialConnectionId: x.id, media: [image] });
    const requests = captureRequests();
    server.use(
      http.patch(api(`/api/posts/${post.id}/media/m1`), async ({ request }) => {
        const body = (await request.json()) as { alt_text: string };
        return HttpResponse.json(backendMedia("m1", { alt_text: body.alt_text }));
      }),
    );
    openModal([x], post);

    const badge = await screen.findByTestId("media-alt-badge");
    expect(badge).not.toHaveAttribute("data-filled");
    await user.click(badge);
    fireEvent.change(await screen.findByRole("textbox", { name: "Alt text" }), { target: { value: "A red bike" } });
    await user.click(screen.getByRole("button", { name: "Save alt text" }));

    await waitFor(() => expect(screen.getByTestId("media-alt-badge")).toHaveAttribute("data-filled", "true"));
    expect(screen.getByTestId("media-alt-badge")).toHaveAccessibleName("Edit alt text");
    const [patch] = await requests.matching(`/api/posts/${post.id}/media/m1`);
    expect(patch.jsonBody).toEqual({ alt_text: "A red bike" });
  });
});

describe("@-mentions", () => {
  // Returns the queries asked: a loaded run can stall typing past the debounce
  // and ask "a" first, and the list closes while "al" is pending.
  function mentionsAnswer(connectionId: string) {
    const asked: string[] = [];
    server.use(
      http.get(api(`/api/accounts/${connectionId}/mentions`), ({ request }) => {
        asked.push(new URL(request.url).searchParams.get("q") ?? "");
        return HttpResponse.json({
          connection_id: connectionId, platform: "bluesky", state: "available", query: "al",
          results: [{ handle: "alice.bsky.social", display_name: "Alice", avatar_url: null, verified: null, source: "search" }],
        });
      }),
    );
    return asked;
  }

  it("inserts a handle in a single post", async () => {
    const user = setup();
    const bsky = makeBlueskyConnector({ platform_username: "me.bsky.social" });
    const asked = mentionsAnswer(bsky.id);
    openModal([bsky], makePost({ content: "", socialConnectionId: bsky.id }));

    const box = (await screen.findByPlaceholderText("Write your post...")) as HTMLTextAreaElement;
    await user.type(box, "Hi @al");
    await waitFor(() => expect(asked).toContain("al"));
    await screen.findByRole("option", { name: /alice\.bsky\.social/ });
    await user.keyboard("{Enter}");

    await waitFor(() => expect(box.value).toBe("Hi @alice.bsky.social "));
  });

  it("keeps every fast keystroke in a later thread part while the list opens, and inserts the handle there", async () => {
    const user = setup();
    const bsky = makeBlueskyConnector({ platform_username: "me.bsky.social" });
    mentionsAnswer(bsky.id);
    openModal([bsky], makePost({
      content: "part one", socialConnectionId: bsky.id, isThread: true,
      segments: [makePostSegment({ content: "" }), makePostSegment({ content: "" })],
    }));

    for (const [placeholder, key, after] of [
      ["Add part 2...", "{Escape}", "ping @ali"],
      ["Add part 3...", "{Enter}", "ping @alice.bsky.social "],
    ]) {
      const part = (await screen.findByPlaceholderText(placeholder)) as HTMLTextAreaElement;
      await user.type(part, "ping @ali");
      expect(part.value).toBe("ping @ali");
      await screen.findByRole("option", { name: /alice\.bsky\.social/ });
      expect(part.value).toBe("ping @ali");
      await user.keyboard(key);
      await waitFor(() => expect(part.value).toBe(after));
    }
  });
});

describe("repeat", () => {
  it("sets a weekly repeat on a scheduled post, notes X's duplicate rule, then clears it", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "weekly tip", socialConnectionId: x.id });
    const row = makeScheduledPost({ postId: post.id, socialConnectionId: x.id, scheduledAt: "2099-01-05T09:00:00Z" });
    const requests = captureRequests();
    const none = { post_id: post.id, interval: null, until: null, next_occurrence_at: null, source_post_id: null, paused_by_post_id: null, warnings: [] };
    server.use(
      http.get(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json(none)),
      http.put(api(`/api/posts/${post.id}/repeat`), async ({ request }) => {
        const body = (await request.json()) as { interval: string; until: string | null };
        return HttpResponse.json({
          ...none, interval: body.interval, until: body.until, next_occurrence_at: "2099-01-12T09:00:00Z",
          warnings: [{ code: "x_duplicate_content", connection_ids: [x.id] }],
        });
      }),
      http.delete(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json(none)),
    );
    openModal([x], post, [row]);

    await user.click(await screen.findByTestId("composer-repeat-trigger"));
    await user.click(screen.getByRole("radio", { name: "Every week" }));

    await waitFor(() => expect(screen.getByTestId("composer-repeat-trigger")).toHaveTextContent("Repeats every week"));
    // Inline in the footer, the notes are the trigger's hint.
    expect(hintOf(screen.getByTestId("composer-repeat-trigger"))).toContain(X_DUPLICATE);
    const [put] = (await requests.matching(`/api/posts/${post.id}/repeat`)).filter((r) => r.method === "PUT");
    expect(put.jsonBody).toEqual({ interval: "1w", until: null });

    await user.click(screen.getByTestId("composer-repeat-trigger"));
    await user.click(screen.getByTestId("composer-repeat-clear"));
    await waitFor(() => expect(screen.getByTestId("composer-repeat-trigger")).toHaveTextContent(/^Repeat$/));
    expect(hintOf(screen.getByTestId("composer-repeat-trigger")) ?? "").not.toContain(X_DUPLICATE);
    expect((await requests.matching(`/api/posts/${post.id}/repeat`)).some((r) => r.method === "DELETE")).toBe(true);
  });

  it("an end before the first copy is refused and said beside the control", async () => {
    const user = setup();
    const x = makeXConnector();
    const post = makePost({ socialConnectionId: x.id });
    const row = makeScheduledPost({ postId: post.id, socialConnectionId: x.id, scheduledAt: "2099-01-05T09:00:00Z" });
    const weekly = { post_id: post.id, interval: "1w", until: null, next_occurrence_at: "2099-01-12T09:00:00Z", source_post_id: null, paused_by_post_id: null, warnings: [] };
    server.use(
      http.get(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json(weekly)),
      http.put(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json({
        detail: "The repeat ends before its first copy. Choose a later end date.",
        code: "repeat_until_before_first", first_occurrence_at: "2099-01-12T09:00:00Z",
      }, { status: 400 })),
    );
    openModal([x], post, [row]);

    await waitFor(() => expect(screen.getByTestId("composer-repeat-trigger")).toHaveTextContent("Repeats every week"));
    await user.click(screen.getByTestId("composer-repeat-trigger"));
    const until = screen.getByTestId("composer-repeat-until") as HTMLInputElement;
    expect(until.min).toBe("2099-01-12");
    fireEvent.change(until, { target: { value: "2099-01-08" } });

    expect(await screen.findByTestId("composer-repeat-error")).toHaveTextContent(/after this end date/);
    expect(screen.getByTestId("composer-repeat-trigger")).toHaveTextContent(/^Repeats every week$/);
  });

  it("a copy in a series cannot change the repeat", async () => {
    const x = makeXConnector();
    const post = makePost({ socialConnectionId: x.id });
    const row = makeScheduledPost({ postId: post.id, socialConnectionId: x.id, scheduledAt: "2099-01-05T09:00:00Z" });
    server.use(http.get(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json({
      post_id: post.id, interval: null, until: null, next_occurrence_at: null, source_post_id: "origin", paused_by_post_id: null, warnings: [],
    })));
    openModal([x], post, [row]);

    const trigger = await screen.findByTestId("composer-repeat-trigger");
    await waitFor(() => expect(hintOf(trigger)).toMatch(/one copy of a repeating series/));
    expect(trigger).toBeDisabled();
  });
});

describe("tags", () => {
  it("a tag picked in the header goes on the post and shows as a chip", async () => {
    const user = setup();
    const x = makeXConnector();
    const post = makePost({ content: "hello", socialConnectionId: x.id });
    const launch = { id: "l1", name: "Launch", color: "spot" };
    const requests = captureRequests();
    server.use(
      http.get(api("/api/post-labels"), () => HttpResponse.json({ labels: [launch], colors: ["spot"], default_color: "spot" })),
      http.put(api(`/api/posts/${post.id}/labels/l1`), () => HttpResponse.json({ post_id: post.id, labels: [launch] })),
    );
    openModal([x], post);

    await user.click(await screen.findByRole("button", { name: "Tags" }));
    await user.click(await screen.findByRole("checkbox", { name: /Launch/ }));

    const chips = await screen.findByTestId("composer-label-chips");
    expect(chips).toHaveTextContent("Launch");
    expect((await requests.matching(`/api/posts/${post.id}/labels/l1`))[0].method).toBe("PUT");
  });
});

describe("Q1 qa follow-ups", () => {

  it("the Original of a multi-account thread names no account on its later parts", async () => {
    const x = makeXConnector({ platform_username: "alice" });
    const bsky = makeBlueskyConnector({ platform_username: "bob" });
    const post = makePost({
      content: "part one", socialConnectionId: x.id, isThread: true,
      segments: [makePostSegment({ content: "part two" })],
      perConnectionSettings: { [bsky.id]: { target: true } },
    });
    openModal([x, bsky], post);
    await planRead();

    const parts = await screen.findAllByTestId("thread-part");
    expect(parts[1]).not.toHaveTextContent("@alice");
    expect(parts[1]).not.toHaveTextContent("@bob");
    // Its card counts against the tightest destination (X's 280 under Bluesky's 300).
    expect(within(parts[1]).getByTestId("part-counter")).toHaveTextContent("8 / 280");
  });

  it("an account's own tab shows the waits and the first comment read only", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const threads = makeThreadsConnector({ platform_username: "tina" });
    const post = makePost({
      content: "part one", socialConnectionId: x.id, isThread: true,
      segments: [makePostSegment({ content: "part two", delaySeconds: 300 })],
      firstComment: "Source: example.com", firstCommentDelaySeconds: 120,
      perConnectionSettings: { [threads.id]: { target: true } },
    });
    openModal([x, threads], post);

    await user.click(await screen.findByRole("tab", { name: /@tina/ }));
    // Its tab shows the shared text until the user asks for its own.
    expect(screen.getByTestId("composer-inherited-text")).toHaveTextContent("part two");
    await user.click(screen.getByRole("button", { name: "Edit only for @tina" }));

    const parts = await screen.findAllByTestId("thread-part");
    expect(within(parts[1]).getByTestId("part-delay-readonly")).toHaveAccessibleName("Wait 5 min");
    expect(screen.queryByTestId("part-delay-trigger")).toBeNull();
    // Account versions carry text. Upload and library controls belong to the
    // canonical part whose media every version at that position will send: shown off, with the reason.
    expect(within(parts[0]).getByTestId("composer-media-menu")).toBeDisabled();
    const comment = screen.getByTestId("first-comment-readonly");
    expect(comment).toHaveTextContent("Source: example.com");
    expect(within(comment).getByTestId("part-delay-readonly")).toHaveAccessibleName("Wait 2 min");
    expect(comment).toHaveTextContent(/Edit the first comment under All channels/);
    await user.click(screen.getByRole("tab", { name: /All channels/ }));
    const sharedPart = (await screen.findAllByTestId("thread-part"))[0];
    expect(within(sharedPart).getByTestId("composer-media-menu")).toBeEnabled();
    expect(sharedPart.querySelector('input[type="file"]')).toBeInTheDocument();
  });
});

function openDraft(connectors: ConnectorResponse[], post: Post) {
  vi.mocked(listPostRows).mockResolvedValue([]);
  return renderWith(
    <CreatePostModal
      open onOpenChange={vi.fn()} connectors={connectors} filterConnectionId={null} onPostCreated={vi.fn()}
      initialPost={post} initialScheduledPosts={[]} initialScheduleMode initialScheduledAt="2099-01-05T09:00:00Z"
    />,
    { auth: true, referenceData: true },
  );
}

describe("a repeat chosen before the post is scheduled", () => {
  it("is set once the schedule is saved", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "every week", socialConnectionId: x.id });
    const requests = captureRequests();
    server.use(
      http.put(api(`/api/posts/${post.id}/repeat`), async ({ request }) => HttpResponse.json({
        post_id: post.id, ...(await request.json() as object), next_occurrence_at: null, source_post_id: null, paused_by_post_id: null, warnings: [],
      })),
    );
    renderWith(
      <CreatePostModal
        open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()}
        initialPost={post} initialScheduledPosts={[]} initialScheduleMode initialScheduledAt="2099-01-05T09:00:00Z"
      />,
      { auth: true, referenceData: true },
    );

    await user.click(await screen.findByTestId("composer-repeat-trigger"));
    await user.click(screen.getByRole("radio", { name: "Every day" }));
    const trigger = screen.getByTestId("composer-repeat-trigger");
    expect(hintOf(trigger)).toContain("Set when you schedule or add to queue. Save draft and Publish now don't keep it.");
    expect(hintOf(trigger)).toContain(X_DUPLICATE);
    const writes = async () => (await requests.matching(`/api/posts/${post.id}/repeat`)).filter((r) => r.method !== "GET");
    expect(await writes()).toHaveLength(0);

    await user.click(screen.getByTestId("composer-primary"));

    await waitFor(async () => expect(await writes()).toHaveLength(1));
    const [put] = await writes();
    expect(put.method).toBe("PUT");
    expect(put.jsonBody).toEqual({ interval: "1d", until: null });
  });

  it("Save draft says the repeat was not kept", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "every week", socialConnectionId: x.id });
    openDraft([x], post);

    await user.click(await screen.findByTestId("composer-repeat-trigger"));
    await user.click(screen.getByRole("radio", { name: "Every day" }));
    await user.click(screen.getByTestId("composer-split-menu"));
    await user.click(await screen.findByTestId("composer-split-draft"));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      expect.stringMatching(/^Draft saved for /),
      expect.objectContaining({
        description: "The repeat wasn't kept. Set it when you schedule.",
        action: expect.objectContaining({ label: "Open" }),
      }),
    ));
  });
});

describe("a draft that still holds a repeat (its schedule was cancelled)", () => {
  const held = (postId: string) => ({
    post_id: postId, interval: "1w", until: null, next_occurrence_at: null, source_post_id: null, paused_by_post_id: null, warnings: [],
  });

  it("shows it, says it starts again, and turns it off at once", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "every week", socialConnectionId: x.id });
    const requests = captureRequests();
    server.use(
      http.get(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json(held(post.id))),
      http.delete(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json({ ...held(post.id), interval: null })),
    );
    openDraft([x], post);

    const trigger = await screen.findByTestId("composer-repeat-trigger");
    await waitFor(() => expect(trigger).toHaveTextContent("Repeats every week"));
    expect(hintOf(trigger)).toContain("Starts again when you schedule this post.");

    await user.click(trigger);
    await user.click(screen.getByTestId("composer-repeat-clear"));
    await waitFor(() => expect(screen.getByTestId("composer-repeat-trigger")).toHaveTextContent(/^Repeat$/));
    expect((await requests.matching(`/api/posts/${post.id}/repeat`)).map((r) => r.method)).toEqual(["GET", "DELETE"]);
  });

  it("a new choice takes its place: the old one goes before the schedule, the new one after", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "every week", socialConnectionId: x.id });
    const requests = captureRequests();
    server.use(
      http.get(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json(held(post.id))),
      http.delete(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json({ ...held(post.id), interval: null })),
      http.put(api(`/api/posts/${post.id}/repeat`), () => HttpResponse.json({ ...held(post.id), interval: "1d" })),
    );
    openDraft([x], post);

    const trigger = await screen.findByTestId("composer-repeat-trigger");
    await waitFor(() => expect(trigger).toHaveTextContent("Repeats every week"));
    // The same choice again changes nothing.
    await user.click(trigger);
    await user.click(screen.getByRole("radio", { name: "Every week" }));
    await user.click(trigger);
    await user.click(screen.getByRole("radio", { name: "Every day" }));
    await waitFor(() => expect(trigger).toHaveTextContent("Repeats every day"));
    await user.click(screen.getByTestId("composer-primary"));

    await waitFor(async () => expect((await requests.matching(`/api/posts/${post.id}/repeat`)).map((r) => r.method))
      .toEqual(["GET", "DELETE", "PUT"]));
  });

  it("a read that failed holds Schedule until Retry", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "every week", socialConnectionId: x.id });
    let calls = 0;
    server.use(http.get(api(`/api/posts/${post.id}/repeat`), () => (calls++ === 0
      ? new HttpResponse(null, { status: 500 })
      : HttpResponse.json(held(post.id)))));
    openDraft([x], post);

    await user.click(await screen.findByTestId("composer-repeat-retry"));
    await waitFor(() => expect(screen.getByTestId("composer-repeat-trigger")).toHaveTextContent("Repeats every week"));
    await waitFor(() => expect(screen.getByTestId("composer-primary")).toBeEnabled());
  });
});

describe("A past time on a new schedule", () => {
  it("the primary keeps its word and waits, Save draft stays, and the issues say why", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    renderWith(
      <CreatePostModal
        open onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={x.id} onPostCreated={vi.fn()}
        initialScheduledAt="2099-01-05T09:00:00Z"
      />,
      { auth: true, referenceData: true },
    );
    const editor = await waitFor(() => {
      const element = document.querySelector<HTMLTextAreaElement>('[data-composer-editor="single"]');
      if (!element) throw new Error("no editor");
      return element;
    });
    await user.type(editor, "hello");
    await user.click(screen.getByTestId("composer-when"));
    fireEvent.change(await screen.findByTestId("composer-when-date"), { target: { value: "2020-01-05" } });
    await user.keyboard("{Escape}");

    await waitFor(() => expect(screen.getByTestId("composer-primary")).toBeDisabled());
    expect(screen.getByTestId("composer-primary")).toHaveTextContent("Schedule");
    expect(screen.getByRole("button", { name: "Save draft" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "1 issue" }));
    expect(screen.getByTestId("composer-issue")).toHaveTextContent("X @alice: Pick a time in the future");
  });
});
