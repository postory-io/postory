/**
 * An account that needs a reconnect stays an account of the post. Opening an
 * X+Bluesky draft (from /drafts, or a Studio card's Edit & Schedule) whose X
 * token expired used to drop X from the composer: no X version tab, the post
 * opened as a Bluesky-only one, and a save sent Bluesky alone as the draft's
 * accounts — the reopened draft had lost X and its version. Since
 * opens ticked in the channel row with its Reconnect badge and its version
 * tab; the footer names it as the one reason auto-publish waits (a reminder
 * still goes), and only the user's own click on its avatar takes it out.
 * Judged on the wire: the save's `target_connection_ids` and the plan's creates.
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

import { toast } from "sonner";
import { CreatePostModal } from "@/components/post/CreatePostModal";
import { resetPostLabelsCache } from "@/components/labels/usePostLabels";
import { makeBlueskyConnector, makeXConnector } from "@/test/factories/connectors";
import { makePost } from "@/test/factories/posts";
import { makeScheduledPost } from "@/test/factories/scheduling";
import { captureRequests } from "@/test/msw/record";
import { renderWith } from "@/test/render/providers";
import { fireEvent, screen, waitFor, within, userEvent } from "@/test/render";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";
import { listPostRows } from "@/services/scheduled-posts";

type OpenAs = { scheduleAll?: boolean; publishNow?: boolean; rows?: ScheduledPost[] };

function openModal(connectors: ConnectorResponse[], initialPost: Post, as: OpenAs = {}) {
  vi.mocked(listPostRows).mockResolvedValue([...(as.rows ?? [])]);
  return renderWith(
    <CreatePostModal
      open
      initialScheduleMode={as.scheduleAll ? true : undefined}
      initialScheduleAll={as.scheduleAll}
      initialPublishNow={as.publishNow}
      onOpenChange={vi.fn()}
      connectors={connectors}
      filterConnectionId={null}
      onPostCreated={vi.fn()}
      initialPost={initialPost}
      initialScheduledPosts={as.rows ?? []}
    />,
    { auth: true, referenceData: true },
  );
}

const setup = () => userEvent.setup({ delay: null });
const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
// A channel's avatar is named "@handle · Network", then its state, if any.
const channel = (handle: string) => screen.getByRole("button", { name: new RegExp(`^@${escape(handle)} · `) });
const primary = () => screen.getByTestId("composer-primary");

beforeEach(() => resetPostLabelsCache());

function expiredXAndBluesky() {
  const x = makeXConnector({ platform_username: "alice", token_status: "expired" });
  const bsky = makeBlueskyConnector({ platform_username: "bob.bsky.social" });
  // Bluesky is the primary; X is the post's other account, with its own version.
  const post = makePost({
    content: "for both", socialConnectionId: bsky.id,
    perConnectionSettings: { [x.id]: { target: true, contentOverride: "X version" } },
  });
  return { x, bsky, post };
}

async function savedPost(requests: ReturnType<typeof captureRequests>, postId: string) {
  const put = await waitFor(async () => {
    const found = (await requests.matching(new RegExp(`/api/posts/${postId}$`))).find((r) => r.method === "PUT");
    if (!found) throw new Error("no save yet");
    return found;
  });
  return put.jsonBody as {
    target_connection_ids?: string[];
    connection_content_overrides?: Record<string, string | null>;
  };
}

async function scheduleBodies(requests: ReturnType<typeof captureRequests>) {
  return waitFor(async () => {
    const bodies = (await requests.matching("/api/v1/scheduled-posts/"))
      .filter((request) => request.method === "POST")
      .map((request) => request.jsonBody as { entries?: { social_connection_id: string; when?: string }[]; mode?: string });
    if (bodies.length === 0) throw new Error("not scheduled yet");
    return bodies;
  });
}

async function expectXKept() {
  // X is ticked with its Reconnect badge...
  await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));
  expect(screen.getByRole("button", { name: "Reconnect @alice" })).toBeInTheDocument();
  // ...and it is still an account of the post, with its version tab.
  expect(screen.getByRole("tab", { name: /@alice/ })).toBeInTheDocument();
}

describe("an account that needs a reconnect stays in the post", () => {
  it("posts list Edit & Schedule: X stays ticked with its version; Save draft keeps it", async () => {
    const user = setup();
    const { x, bsky, post } = expiredXAndBluesky();
    const requests = captureRequests();
    openModal([x, bsky], post);

    await waitFor(() => expect(channel("bob.bsky.social")).toHaveAttribute("aria-pressed", "true"));
    await expectXKept();
    await user.click(screen.getByRole("button", { name: "Save draft" }));

    const body = await savedPost(requests, post.id);
    expect(new Set(body.target_connection_ids)).toEqual(new Set([bsky.id, x.id]));
    // X's version is not cleared.
    expect(body.connection_content_overrides?.[x.id]).toBe("X version");
  });

  it("auto-publish waits on X's reconnect, named in the issues; a reminder schedules both and keeps X", async () => {
    const user = setup();
    const { x, bsky, post } = expiredXAndBluesky();
    const requests = captureRequests();
    openModal([x, bsky], post);

    await expectXKept();
    expect(primary()).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "1 issue" }));
    expect(screen.getByTestId("composer-issue")).toHaveTextContent("@alice");
    await user.keyboard("{Escape}");

    await user.click(screen.getByTestId("composer-when"));
    await user.click(within(screen.getByTestId("composer-when-popover")).getByRole("switch", { name: /Remind me/ }));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(primary()).toHaveTextContent("Set reminder"));
    expect(primary()).toBeEnabled();
    await user.click(primary());

    const body = await savedPost(requests, post.id);
    expect(new Set(body.target_connection_ids)).toEqual(new Set([bsky.id, x.id]));
    // The new deliveries, whichever write carries them (a plan's creates, or entries).
    const created = await waitFor(async () => {
      const rows = (await requests.matching("/api/v1/scheduled-posts")).flatMap((request) => {
        const sent = request.jsonBody as {
          mode?: string
          entries?: { social_connection_id: string; mode?: string }[]
          create?: { social_connection_id: string; mode?: string }[]
        } | null;
        return [
          ...(sent?.entries ?? []).map((row) => ({ id: row.social_connection_id, mode: row.mode ?? sent?.mode })),
          ...(sent?.create ?? []).map((row) => ({ id: row.social_connection_id, mode: row.mode ?? sent?.mode })),
        ];
      });
      if (rows.length === 0) throw new Error("not scheduled yet");
      return rows;
    });
    expect(new Set(created.map((row) => row.id))).toEqual(new Set([bsky.id, x.id]));
    expect(created.every((row) => row.mode === "reminder")).toBe(true);
  });

  it("Add to queue waits on X's reconnect and writes nothing; with X taken out, Bluesky is queued", async () => {
    const user = setup();
    const { x, bsky, post } = expiredXAndBluesky();
    const requests = captureRequests();
    openModal([x, bsky], post);

    await expectXKept();
    await user.click(screen.getByRole("button", { name: "More ways to send" }));
    await user.click(screen.getByRole("menuitem", { name: "Add to queue" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Reconnect every selected channel before scheduling.", expect.objectContaining({ action: expect.objectContaining({ label: "Reconnect now" }) })));
    expect(await requests.matching("/api/v1/scheduled-posts/")).toHaveLength(0);

    // The user's own click takes X out of the post (its version goes, with an undo).
    await user.click(channel("alice"));
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "false"));
    await user.click(screen.getByRole("button", { name: "More ways to send" }));
    await user.click(screen.getByRole("menuitem", { name: "Add to queue" }));

    const [queued] = await scheduleBodies(requests);
    expect(queued).toMatchObject({ entries: [{ social_connection_id: bsky.id, when: "next_slot" }] });
  });

  it("the calendar: once Bluesky is scheduled, a reopen still has X, and Save text only keeps X's edited version", async () => {
    const user = setup();
    const { x, bsky, post } = expiredXAndBluesky();
    const at = new Date(Date.now() + 48 * 3_600_000);
    at.setMinutes(0, 0, 0);
    const row = makeScheduledPost({ postId: post.id, socialConnectionId: bsky.id, scheduledAt: at.toISOString() });
    const requests = captureRequests();
    openModal([x, bsky], post, { rows: [row] });

    await waitFor(() => expect(channel("bob.bsky.social")).toHaveAttribute("aria-pressed", "true"));
    await expectXKept();
    // Update waits on X's reconnect (it has no delivery yet and is set to auto-publish).
    expect(primary()).toHaveTextContent("Update");
    expect(primary()).toBeDisabled();

    // An edit to X's own version, saved with the text.
    await user.click(screen.getByRole("tab", { name: /@alice/ }));
    fireEvent.change(screen.getByPlaceholderText("Write your post..."), { target: { value: "X version, edited" } });
    await user.click(screen.getByRole("button", { name: "Save text only" }));

    const body = await savedPost(requests, post.id);
    expect(new Set(body.target_connection_ids)).toEqual(new Set([bsky.id, x.id]));
    expect(body.connection_content_overrides?.[x.id]).toBe("X version, edited");
  });

  it("a Studio card's Pick a time… (schedule all) opens the date with X kept", async () => {
    const { x, bsky, post } = expiredXAndBluesky();
    openModal([x, bsky], post, { scheduleAll: true });

    await waitFor(() => expect(channel("bob.bsky.social")).toHaveAttribute("aria-pressed", "true"));
    await expectXKept();
    expect(await screen.findByTestId("composer-when-popover")).toBeInTheDocument();
  });

  it("opened under Publish now: the primary is Publish now…, and X stays in the post", async () => {
    const { x, bsky, post } = expiredXAndBluesky();
    openModal([x, bsky], post, { publishNow: true });

    await waitFor(() => expect(channel("bob.bsky.social")).toHaveAttribute("aria-pressed", "true"));
    await expectXKept();
    expect(primary()).toHaveTextContent("Publish now…");
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("Publish now… sends to Bluesky alone, and the save before it keeps X in the post", async () => {
    const user = setup();
    const { x, bsky, post } = expiredXAndBluesky();
    const requests = captureRequests();
    openModal([x, bsky], post, { publishNow: true });
    await waitFor(() => expect(channel("bob.bsky.social")).toHaveAttribute("aria-pressed", "true"));
    await expectXKept();

    await user.click(primary());
    const confirm = await screen.findByRole("alertdialog");
    await user.click(within(confirm).getByRole("button", { name: "Publish now" }));

    const body = await savedPost(requests, post.id);
    expect(new Set(body.target_connection_ids)).toEqual(new Set([bsky.id, x.id]));
    expect(body.connection_content_overrides?.[x.id]).toBe("X version");
  });
});
