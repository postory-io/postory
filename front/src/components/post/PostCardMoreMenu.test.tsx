/**
 * A post card's one "⋯": the rows the model names, in its
 * order, and for a post that went out its own rows —
 * each scheduled delivery's Stats, Edit on, and Delete from the platforms it went to.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { makePost } from "@/test/factories";
import { renderWithProviders as render, screen, userEvent, waitFor } from "@/test/render";
import { mockRouter } from "@/test/setup";
import { editOnPlatform, getPlatformDeletions, type PlatformDelivery } from "@/services/platformDeletions";
import { duplicatePost } from "@/services/posts";
import type { Post } from "@/types/post";
import { PostCardMoreMenu, useDuplicatePost, type PostCardMenuItem } from "./PostCardMoreMenu";
import type { PostCardMenuAction } from "./postCardActions";

/** A card that went out: Duplicate, then its published rows, then the surface's end rows. */
function PublishedMenu({ post, end = {} }: { post: Post; end?: Partial<Record<PostCardMenuAction, PostCardMenuItem>> }) {
  const { duplicate } = useDuplicatePost(post.id);
  return (
    <PostCardMoreMenu
      order={{ main: ["open", "duplicate", "published"], end: Object.keys(end) as PostCardMenuAction[] }}
      items={{ duplicate: { icon: null, label: "Duplicate", onClick: () => void duplicate() }, ...end }}
      publishedPostId={post.id}
    />
  );
}

vi.mock("@/services/platformDeletions", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/platformDeletions")>()),
  getPlatformDeletions: vi.fn(),
  editOnPlatform: vi.fn(),
}));
vi.mock("@/services/posts", () => ({ duplicatePost: vi.fn() }));
vi.mock("@/components/calendar/cards/PostStatsPanel", () => ({
  PostStatsPanel: ({ scheduledPostId }: { scheduledPostId: string }) => <div data-testid="stats">{scheduledPostId}</div>,
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

function delivery(over: Partial<PlatformDelivery>): PlatformDelivery {
  return {
    delivery_kind: "scheduled", delivery_id: "d1", connection_id: "cx", platform: "x", username: "alice",
    capability: "available", status: "published", parts_total: 1, parts_deleted: 0, failure_code: null, ...over,
  };
}

const post = makePost({ id: "p1", status: "archived", publishedAt: "2026-08-01T10:00:00Z", deliveredConnectionIds: ["cx"] });

beforeEach(() => { vi.clearAllMocks(); });

describe("PostCardMoreMenu", () => {
  it("offers Duplicate, the delivery's Stats and Delete from X", async () => {
    vi.mocked(getPlatformDeletions).mockResolvedValue([delivery({ delivery_id: "sched-1" })]);
    render(<PublishedMenu post={post} />);

    await userEvent.click(screen.getByTestId("post-card-menu"));
    expect(screen.getByTestId("post-card-menu-duplicate")).toHaveTextContent("Duplicate");
    expect(screen.getByTestId("published-menu-delete-platform")).toHaveTextContent("Delete from X");
    await userEvent.click(await screen.findByTestId("published-menu-stats"));
    expect(screen.getByTestId("stats")).toHaveTextContent("sched-1");
  });

  it("draws the model's rows in its order, a line before the end rows, and closes on a move", async () => {
    vi.mocked(getPlatformDeletions).mockResolvedValue([]);
    const onArchive = vi.fn();
    render(
      <PublishedMenu
        post={post}
        end={{ archive: { icon: null, label: "Move to Archive", onClick: onArchive }, delete_permanently: { icon: null, label: "Delete permanently", onClick: vi.fn(), danger: true } }}
      />,
    );

    await userEvent.click(screen.getByTestId("post-card-menu"));
    await waitFor(() => expect(getPlatformDeletions).toHaveBeenCalledWith("p1"));
    const menu = screen.getByTestId("post-card-menu-content");
    expect([...menu.querySelectorAll("button")].map((r) => r.textContent)).toEqual(["Duplicate", "Move to Archive", "Delete permanently"]);
    expect(menu.querySelector("[role=separator]")).not.toBeNull();
    expect(screen.getByTestId("post-card-menu-delete_permanently")).toHaveClass("text-block-text");
    await userEvent.click(screen.getByTestId("post-card-menu-archive"));
    expect(onArchive).toHaveBeenCalledOnce();
    await waitFor(() => expect(screen.queryByTestId("post-card-menu-content")).toBeNull());
  });

  it("has no Stats for a Publish now delivery: its numbers live on no schedule row", async () => {
    vi.mocked(getPlatformDeletions).mockResolvedValue([delivery({ delivery_kind: "direct" })]);
    render(<PublishedMenu post={post} />);

    await userEvent.click(screen.getByTestId("post-card-menu"));
    await waitFor(() => expect(getPlatformDeletions).toHaveBeenCalledWith("p1"));
    expect(screen.queryByTestId("published-menu-stats")).toBeNull();
  });

  it("duplicates into a draft and opens it on Drafts", async () => {
    vi.mocked(getPlatformDeletions).mockResolvedValue([]);
    vi.mocked(duplicatePost).mockResolvedValue(makePost({ id: "copy-1", status: "draft" }));
    render(<PublishedMenu post={post} />);

    await userEvent.click(screen.getByTestId("post-card-menu"));
    await userEvent.click(screen.getByTestId("post-card-menu-duplicate"));
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/calendar?view=list&status=drafts&focus=copy-1"));
  });

  it("offers no Delete from a platform whose delete is not available yet (Threads)", async () => {
    vi.mocked(getPlatformDeletions).mockResolvedValue([
      delivery({ platform: "threads", username: "alice", capability: "not_available_yet" }),
    ]);
    render(<PublishedMenu post={post} />);

    await userEvent.click(screen.getByTestId("post-card-menu"));
    await screen.findByTestId("published-menu-stats");
    expect(screen.queryByTestId("published-menu-delete-platform")).toBeNull();
  });

  it("names only the platforms it can delete from on a mixed post", async () => {
    vi.mocked(getPlatformDeletions).mockResolvedValue([
      delivery({ delivery_id: "dx" }),
      delivery({ delivery_id: "dt", connection_id: "ct", platform: "threads", capability: "not_available_yet" }),
    ]);
    render(<PublishedMenu post={post} />);

    await userEvent.click(screen.getByTestId("post-card-menu"));
    expect(await screen.findByTestId("published-menu-delete-platform")).toHaveTextContent(/^Delete from X$/);
  });

  it("still offers Delete from X when the account needs a reconnect: the dialog says so", async () => {
    vi.mocked(getPlatformDeletions).mockResolvedValue([delivery({ capability: "needs_reconnect" })]);
    render(<PublishedMenu post={post} />);

    await userEvent.click(screen.getByTestId("post-card-menu"));
    expect(await screen.findByTestId("published-menu-delete-platform")).toHaveTextContent("Delete from X");
  });

  it("offers no Delete from a platform Postory cannot delete from, or a copy already deleted", async () => {
    vi.mocked(getPlatformDeletions).mockResolvedValue([
      delivery({ delivery_id: "a", capability: "unsupported" }),
      delivery({ delivery_id: "b", status: "deleted" }),
    ]);
    render(<PublishedMenu post={post} />);

    await userEvent.click(screen.getByTestId("post-card-menu"));
    await screen.findAllByTestId("published-menu-stats");
    expect(screen.queryByTestId("published-menu-delete-platform")).toBeNull();
  });

  it("edits a Facebook post's live text where its account may, and only there", async () => {
    const fb = delivery({ delivery_id: "fb-1", platform: "facebook", username: "Reverie", edit_capability: "available", text: "Old text" });
    vi.mocked(getPlatformDeletions).mockResolvedValue([fb, delivery({ edit_capability: "unsupported" })]);
    vi.mocked(editOnPlatform).mockResolvedValue({ ...fb, text: "New text" });
    render(<PublishedMenu post={post} />);

    await userEvent.click(screen.getByTestId("post-card-menu"));
    const rows = await screen.findAllByTestId("published-menu-edit-platform");
    expect(rows.map((r) => r.textContent)).toEqual(["Edit on Facebook"]);
    await userEvent.click(rows[0]);
    const box = await screen.findByTestId("platform-edit-text");
    expect(box).toHaveValue("Old text");
    expect(screen.getByTestId("platform-edit-submit")).toBeDisabled();
    await userEvent.clear(box);
    await userEvent.type(box, "New text");
    await userEvent.click(screen.getByTestId("platform-edit-submit"));
    await waitFor(() => expect(editOnPlatform).toHaveBeenCalledWith("p1", "fb-1", "New text"));
    await waitFor(() => expect(screen.queryByTestId("platform-edit-text")).toBeNull());
  });
});
