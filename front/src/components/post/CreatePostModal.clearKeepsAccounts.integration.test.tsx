/**
 * A post's accounts leave it only by the user's own click. The old Schedule and
 * Publish now boxes' "Clear" collapsed an X+Bluesky post to its primary
 * account alone: the other account's version tab went, and a save sent only
 * the primary as the draft's accounts, so the reopened draft (and its Studio
 * card) lost the account. Since there is no Clear: the channel row is
 * the post's accounts, a click on an avatar takes one out (its version with an
 * undo), and Select all lives in the row's "+N" list.
 * Judged on the wire: the save's `target_connection_ids`.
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

import type { Mock } from "vitest";
import { act } from "react";
import { toast } from "sonner";
import { CreatePostModal } from "@/components/post/CreatePostModal";
import { resetPostLabelsCache } from "@/components/labels/usePostLabels";
import { fireToastAction } from "@/test/fakes/toast";
import { makeBlueskyConnector, makeXConnector } from "@/test/factories/connectors";
import { makePost } from "@/test/factories/posts";
import { captureRequests } from "@/test/msw/record";
import { renderWith } from "@/test/render/providers";
import { screen, waitFor, userEvent } from "@/test/render";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";

function openModal(connectors: ConnectorResponse[], initialPost?: Post, initialPublishNow = false) {
  return renderWith(
    <CreatePostModal
      open
      initialPublishNow={initialPublishNow}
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
const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
// A channel's avatar is named "@handle · Network", then its state, if any.
const channel = (handle: string) => screen.getByRole("button", { name: new RegExp(`^@${escape(handle)} · `) });

beforeEach(() => resetPostLabelsCache());

function xAndBluesky(xVersion?: string) {
  const x = makeXConnector({ platform_username: "alice" });
  const bsky = makeBlueskyConnector({ platform_username: "bob.bsky.social" });
  // Bluesky is the primary; X is the post's other account.
  const post = makePost({
    content: "for both", socialConnectionId: bsky.id,
    perConnectionSettings: { [x.id]: { target: true, ...(xVersion ? { contentOverride: xVersion } : {}) } },
  });
  return { x, bsky, post };
}

async function savedTargets(requests: ReturnType<typeof captureRequests>, postId: string) {
  const put = await waitFor(async () => {
    const found = (await requests.matching(new RegExp(`/api/posts/${postId}$`))).find((r) => r.method === "PUT");
    if (!found) throw new Error("no save yet");
    return found;
  });
  return put.jsonBody as { target_connection_ids?: string[]; connection_content_overrides?: Record<string, string | null> };
}

describe("a post keeps its own accounts", () => {
  it("opens with both accounts ticked and their tabs; Save draft keeps X", async () => {
    const user = setup();
    const { x, bsky, post } = xAndBluesky();
    const requests = captureRequests();
    openModal([x, bsky], post);

    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));
    expect(channel("bob.bsky.social")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("tab", { name: /@alice/ })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /@bob\.bsky\.social/ })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save draft" }));

    const body = await savedTargets(requests, post.id);
    expect(new Set(body.target_connection_ids)).toEqual(new Set([bsky.id, x.id]));
  });

  // "Select all after Clear" is gone with Clear: Select all is the channel
  // row's "+N" list's (ComposerChannelBar), shown once channels overflow two lines.

  it("a post opened under Publish now has every account of it ticked, and nothing publishes before the confirm", async () => {
    const { x, bsky, post } = xAndBluesky();
    openModal([x, bsky], post, true);

    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));
    expect(channel("bob.bsky.social")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("composer-primary")).toHaveTextContent("Publish now…");
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("unticking an account with its own text drops that text with an undo, and the undo brings both back", async () => {
    const user = setup();
    const { x, bsky, post } = xAndBluesky("X version");
    const requests = captureRequests();
    openModal([x, bsky], post);

    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));
    await user.click(channel("alice"));
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "false"));
    expect(toast).toHaveBeenCalledWith("@alice's own text was removed with the channel", expect.anything());

    act(() => fireToastAction(toast as unknown as Mock));
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));
    expect(screen.getByRole("tab", { name: /@alice/ })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save draft" }));
    const body = await savedTargets(requests, post.id);
    expect(new Set(body.target_connection_ids)).toEqual(new Set([bsky.id, x.id]));
    expect(body.connection_content_overrides?.[x.id]).toBe("X version");
  });

  it("an account the user unticks leaves the post", async () => {
    const user = setup();
    const { x, bsky, post } = xAndBluesky();
    const requests = captureRequests();
    openModal([x, bsky], post);

    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));
    await user.click(channel("alice"));
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "false"));
    await waitFor(() => expect(screen.queryByRole("tab", { name: /@alice/ })).toBeNull());

    await user.click(screen.getByRole("button", { name: "Save draft" }));

    const body = await savedTargets(requests, post.id);
    expect(body.target_connection_ids ?? []).not.toContain(x.id);
  });
});
