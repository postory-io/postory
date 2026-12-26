/**
 * The composer's fields beside the text, judged on the wire:
 * the waits between thread parts, the first comment, every selected account
 * kept on a draft, and "Add to queue" asking each account for its next slot.
 * A field that never reaches the request is a thread that posts at the wrong
 * time or a draft that reopens with accounts missing.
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

import { http, HttpResponse } from "msw";
import { toast } from "sonner";

import { CreatePostModal } from "@/components/post/CreatePostModal";
import { makeBlueskyConnector, makeXConnector } from "@/test/factories/connectors";
import { makePost, makePostSegment } from "@/test/factories/posts";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { fireEvent, screen, waitFor, userEvent } from "@/test/render";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";

function openModal(connectors: ConnectorResponse[], initialPost?: Post) {
  return renderWith(
    <CreatePostModal
      open
      onOpenChange={vi.fn()}
      connectors={connectors}
      filterConnectionId={null}
      onPostCreated={vi.fn()}
      initialPost={initialPost}
      initialScheduledPosts={initialPost ? [] : undefined}
    />,
    { auth: true, referenceData: true },
  );
}

const setup = () => userEvent.setup({ delay: null });
const typeInto = (el: HTMLElement, value: string) => fireEvent.change(el, { target: { value } });

// Ticks each channel in the row; one already ticked (the only account
// opens ticked) stays as it is.
async function pickChannels(user: ReturnType<typeof setup>, ...handles: string[]) {
  for (const handle of handles) {
    const avatar = screen.getByRole("button", { name: new RegExp(`^@${handle} · `) });
    if (avatar.getAttribute("aria-pressed") !== "true") await user.click(avatar);
    await waitFor(() => expect(avatar).toHaveAttribute("aria-pressed", "true"));
  }
}

async function menu(user: ReturnType<typeof setup>, name: string) {
  await user.click(screen.getByRole("button", { name: "More ways to send" }));
  await user.click(screen.getByRole("menuitem", { name }));
}

describe("thread waits and the first comment", () => {
  it("a reopened thread sends its part waits and first comment back on save", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({
      content: "part one",
      socialConnectionId: x.id,
      isThread: true,
      segments: [
        makePostSegment({ content: "part two", delaySeconds: 300 }),
        makePostSegment({ content: "part three" }),
      ],
      firstComment: "Source: example.com",
      firstCommentDelaySeconds: 120,
    });
    const requests = captureRequests();
    openModal([x], post);

    // The saved wait shows on part 2's card (its clock's badge); part 3's clock offers one.
    const triggers = await screen.findAllByTestId("part-delay-trigger");
    expect(triggers[0]).toHaveAccessibleName("Wait before part 2: 5 min");
    expect(triggers[0]).toHaveTextContent("5m");
    expect(triggers[1]).toHaveAccessibleName("Wait before part 3");
    await user.click(triggers[1]);
    await user.click(screen.getByTestId("part-delay-preset-3600"));
    // The stored first comment is the last card, "Comment on post 1", with its own wait.
    expect(screen.getByTestId("first-comment-input")).toHaveValue("Source: example.com");
    expect(screen.getByTestId("first-comment")).toHaveTextContent("Comment on post 1");
    expect(triggers[2]).toHaveAccessibleName("Wait before the first comment: 2 min");

    await user.click(screen.getByRole("button", { name: "Save draft" }));

    await waitFor(async () =>
      expect((await requests.all()).filter((r) => r.method === "PUT" && r.path.startsWith("/api/posts/"))).toHaveLength(1),
    );
    const [put] = (await requests.all()).filter((r) => r.method === "PUT" && r.path.startsWith("/api/posts/"));
    const body = put.jsonBody as {
      parts: Array<{ content: string; delay_seconds?: number | null }>;
      first_comment: string;
      first_comment_delay_seconds: number | null;
    };
    expect(body.parts.map((part) => part.delay_seconds)).toEqual([undefined, 300, 3600]);
    expect(body.first_comment).toBe("Source: example.com");
    expect(body.first_comment_delay_seconds).toBe(120);
  });

  it("the preview shows the waits between parts and the first comment", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({
      content: "part one",
      socialConnectionId: x.id,
      isThread: true,
      segments: [makePostSegment({ content: "part two", delaySeconds: 900 })],
      firstComment: "Read more",
    });
    openModal([x], post);

    // The preview is the right column beside the editor: no tab to open.
    const preview = await screen.findByTestId("composer-preview");
    expect(preview).toHaveTextContent("in 15m");
    expect(preview).toHaveTextContent("First comment");
    expect(preview).toHaveTextContent("Read more");
  });
});

describe("the Studio modal (Edit & Schedule from a Studio card)", () => {
  // Live: the Studio modal offered no "+ wait" and no first comment —
  // only Add to drafts → open from Drafts did. Both now reach the card's draft:
  // the waits through the session save (it re-homes the parts onto the draft),
  // the comment onto the draft itself, which the card's Queue and Publish now re-save.
  // A first comment is no longer started here (a new one is a part):
  // a stored one is edited on its card.
  it("offers part waits and the stored first comment, and saves both to the card's draft", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({
      content: "part one",
      socialConnectionId: x.id,
      isThread: true,
      segments: [makePostSegment({ content: "part two", delaySeconds: 300 })],
      firstComment: "Source: old.example",
    });
    const onApplyContent = vi.fn(async () => {});
    const requests = captureRequests();
    renderWith(
      <CreatePostModal
        open
        onOpenChange={vi.fn()}
        connectors={[x]}
        filterConnectionId={null}
        onPostCreated={vi.fn()}
        initialPost={post}
        initialScheduledPosts={[]}
        sessionId="studio-session"
        onApplyContent={onApplyContent}
      />,
      { auth: true, referenceData: true },
    );

    const [trigger] = await screen.findAllByTestId("part-delay-trigger");
    expect(trigger).toHaveTextContent("5m");
    await user.click(trigger);
    await user.click(screen.getByTestId("part-delay-preset-3600"));
    typeInto(await screen.findByTestId("first-comment-input"), "Source: example.com");

    // The card's account opens ticked, so Save draft is how the text reaches the card.
    await user.click(screen.getByRole("button", { name: "Save draft" }));

    await waitFor(() => expect(onApplyContent).toHaveBeenCalledTimes(1));
    const parts = (onApplyContent.mock.calls[0] as unknown[])[1] as Array<{ delaySeconds?: number | null }>;
    expect(parts.map((part) => part.delaySeconds ?? null)).toEqual([null, 3600]);
    await waitFor(async () =>
      expect((await requests.all()).filter((r) => r.method === "PUT" && r.path === `/api/posts/${post.id}`)).toHaveLength(1),
    );
    const [put] = (await requests.all()).filter((r) => r.method === "PUT" && r.path === `/api/posts/${post.id}`);
    expect(put.jsonBody).toMatchObject({ first_comment: "Source: example.com" });
    // The text and accounts are the session save's alone.
    expect(put.jsonBody).not.toHaveProperty("content");
    expect(put.jsonBody).not.toHaveProperty("target_connection_ids");
  });
});

describe("multi-account drafts", () => {
  it("a draft for two accounts marks both, so a reopen selects them all", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const bsky = makeBlueskyConnector({ platform_username: "bob" });
    const requests = captureRequests();
    openModal([x, bsky]);

    typeInto(screen.getByPlaceholderText("Write your post..."), "for both");
    await pickChannels(user, "alice", "bob");
    await menu(user, "Save draft");

    await waitFor(async () => expect(await requests.count("/api/posts")).toBe(1));
    const [create] = await requests.matching("/api/posts");
    expect((create.jsonBody as { target_connection_ids: string[] }).target_connection_ids.sort())
      .toEqual([x.id, bsky.id].sort());
  });
});

describe("Add to queue", () => {
  it("asks each selected account for its next free slot and says when it goes", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const requests = captureRequests();
    server.use(
      http.post(api("/api/v1/scheduled-posts/"), async ({ request }) => {
        const body = (await request.json()) as { post_id: string; entries: Array<{ social_connection_id: string }> };
        return HttpResponse.json({
          scheduled_posts: body.entries.map((entry, index) => ({
            id: `row-${index}`,
            post_id: body.post_id,
            social_connection_id: entry.social_connection_id,
            user_id: "u",
            scheduled_at: "2030-01-15T14:00:00Z",
            status: "pending",
            mode: "auto",
            created_at: "2030-01-01T00:00:00Z",
            updated_at: "2030-01-01T00:00:00Z",
          })),
          total: body.entries.length,
          pace_warnings: [],
        }, { status: 201 });
      }),
    );
    openModal([x]);

    typeInto(screen.getByPlaceholderText("Write your post..."), "queue me");
    await pickChannels(user, "alice");
    await menu(user, "Add to queue");

    await waitFor(async () => expect(await requests.count("/api/v1/scheduled-posts/")).toBe(1));
    const [schedule] = await requests.matching("/api/v1/scheduled-posts/");
    expect(schedule.jsonBody).toMatchObject({
      entries: [{ social_connection_id: x.id, when: "next_slot" }],
      mode: "auto",
    });
    expect((schedule.jsonBody as { entries: object[] }).entries[0]).not.toHaveProperty("scheduled_at");
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Added to queue",
        expect.objectContaining({ description: expect.stringContaining("@alice") }),
      ),
    );
  });

  it("is not offered while a ticked channel has its posting slots off", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const bsky = makeBlueskyConnector({ platform_username: "bob", slots_enabled: false });
    openModal([x, bsky]);

    typeInto(screen.getByPlaceholderText("Write your post..."), "pick a time");
    await pickChannels(user, "alice");
    await user.click(screen.getByRole("button", { name: "More ways to send" }));
    expect(await screen.findByRole("menuitem", { name: "Add to queue" })).toBeInTheDocument();
    await user.keyboard("{Escape}");

    await pickChannels(user, "bob");
    await user.click(screen.getByRole("button", { name: "More ways to send" }));
    expect(await screen.findByRole("menuitem", { name: "Save draft" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Add to queue" })).toBeNull();
  });

  it("a repeat picked before queueing starts with the queued delivery", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const requests = captureRequests();
    server.use(
      http.post(api("/api/v1/scheduled-posts/"), async ({ request }) => {
        const body = (await request.json()) as { post_id: string; entries: Array<{ social_connection_id: string }> };
        return HttpResponse.json({
          scheduled_posts: body.entries.map((entry, index) => ({
            id: `row-${index}`, post_id: body.post_id, social_connection_id: entry.social_connection_id, user_id: "u",
            scheduled_at: "2030-01-15T14:00:00Z", status: "pending", mode: "auto",
            created_at: "2030-01-01T00:00:00Z", updated_at: "2030-01-01T00:00:00Z",
          })),
          total: body.entries.length,
          pace_warnings: [],
        }, { status: 201 });
      }),
      http.put(api("/api/posts/:id/repeat"), async ({ params, request }) => {
        const body = (await request.json()) as { interval: string; until: string | null };
        return HttpResponse.json({
          post_id: params.id, interval: body.interval, until: body.until,
          next_occurrence_at: "2030-01-22T14:00:00Z", source_post_id: null, paused_by_post_id: null, warnings: [],
        });
      }),
    );
    openModal([x]);

    typeInto(screen.getByPlaceholderText("Write your post..."), "weekly queue");
    await pickChannels(user, "alice");
    // Repeat sits in the footer beside Tags.
    await user.click(await screen.findByTestId("composer-repeat-trigger"));
    await user.click(screen.getByRole("radio", { name: "Every week" }));
    await menu(user, "Add to queue");

    await waitFor(async () => expect(await requests.count("/api/v1/scheduled-posts/")).toBe(1));
    await waitFor(async () => {
      const puts = (await requests.all()).filter((r) => r.method === "PUT" && r.path.endsWith("/repeat"));
      expect(puts).toHaveLength(1);
      expect(puts[0].jsonBody).toEqual({ interval: "1w", until: null });
    });
  });

  it("a pace warning on an explicit time is a warning, not an error", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    server.use(
      http.post(api("/api/v1/scheduled-posts/"), async ({ request }) => {
        const body = (await request.json()) as { post_id: string; entries: Array<{ social_connection_id: string; scheduled_at?: string }> };
        return HttpResponse.json({
          scheduled_posts: [],
          total: 0,
          pace_warnings: body.entries.map((entry) => ({
            social_connection_id: entry.social_connection_id,
            scheduled_at: entry.scheduled_at ?? "2030-01-15T14:00:00Z",
            code: "posting_too_often",
            next_allowed_at: "2030-01-15T16:00:00Z",
          })),
        }, { status: 201 });
      }),
    );
    openModal([x]);

    typeInto(screen.getByPlaceholderText("Write your post..."), "too soon");
    await pickChannels(user, "alice");
    await user.click(screen.getByTestId("composer-primary"));

    await waitFor(() =>
      expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining("@alice posts sooner than its pace allows")),
    );
    expect(toast.error).not.toHaveBeenCalled();
  });
});
