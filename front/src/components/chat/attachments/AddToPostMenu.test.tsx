/** A chat photo onto a post: the viewer's "Add to post…" and the post card's "From this chat". */
import { useState } from "react";
import { describe, expect, it, vi, beforeEach } from "vitest";

import { MessageList } from "@/components/chat/MessageList";
import { renderWithAuth } from "@/test/render/auth";
import { screen, userEvent, waitFor } from "@/test/render";
import { backendIso } from "@/test/support/time";
import type { ActionCard, ChatMessage, ChatPhoto, SessionPost } from "@/types/session";
import { ApiError } from "@/services/api";
import { AddToPostMenu } from "./AddToPostMenu";
import { ChatPhotoPicker, useChatPhotoSource } from "./ChatPhotoPicker";
import { ChatPostsProvider, livePhotos, withAttachedPhoto, withReplacedPhoto } from "./ChatPostsContext";

const attachChatPhotoToPost = vi.fn();
const replaceWithChatPhoto = vi.fn();
const toast = vi.hoisted(() => Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn(), warning: vi.fn() }));
vi.mock("sonner", () => ({ toast }));
vi.mock("@/services/chatPhotoAttach", () => ({
  attachChatPhotoToPost: (...args: unknown[]) => attachChatPhotoToPost(...args),
  replaceWithChatPhoto: (...args: unknown[]) => replaceWithChatPhoto(...args),
}));
const getPostMedia = vi.fn<(_postId: string) => Promise<{ id?: string; file_name: string; status: string }[]>>(async () => []);
vi.mock("@/services/media", () => ({ getPostMedia: (postId: string) => getPostMedia(postId) }));
vi.mock("@/components/chat/tips/useTipEngine", () => ({
  useTipEngine: () => ({ activeTip: null, tipInsertIndex: null, dismissTip: vi.fn() }),
}));

const TS = backendIso();
const photo = (n: number, extra: Partial<ChatPhoto> = {}): ChatPhoto => ({ id: `p${n}`, n, url: `https://cdn.test/p${n}.jpg`, width: 4, height: 3, expired: false, ...extra });
const post = (id: string, text: string): SessionPost => ({
  id, post: text, parts: null, isThread: false, createdAt: TS, updatedAt: TS, archivedAt: null, parentId: null,
  model: null, dbPostId: null, topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
  socialConnectionId: null,
});
const messages: ChatMessage[] = [{ type: "user", content: "caption this", timestamp: TS, attachments: [photo(1), photo(2, { url: null, expired: true })] }];

// The card's Add media ▾ "From this chat" item, as PostCardMediaMenu wires it: shown when the chat has photos for
// this post, shut while the turn runs, opening the picker.
function ChatPhotoSourceButton({ postId }: { postId: string }) {
  const source = useChatPhotoSource(postId);
  const [open, setOpen] = useState(false);
  if (!source) return null;
  return (
    <ChatPhotoPicker postId={postId} open={open} onOpenChange={setOpen}>
      <button type="button" data-testid="composer-media-chat" disabled={source.busy} onClick={() => setOpen(true)}>From this chat</button>
    </ChatPhotoPicker>
  );
}

function renderChat(posts: SessionPost[], busy = false, onAttached = vi.fn()) {
  return renderWithAuth(
    <ChatPostsProvider enabled sessionId="s1" posts={posts} messages={messages} busy={busy} onAttached={onAttached}>
      <MessageList messages={messages} />
      {posts[0] && <ChatPhotoSourceButton postId={posts[0].id} />}
    </ChatPostsProvider>,
  );
}

describe("Add to post", () => {
  beforeEach(() => { attachChatPhotoToPost.mockReset(); });

  it("lists the chat's posts by number and first words and attaches the photo to the one picked", async () => {
    const user = userEvent.setup();
    const onAttached = vi.fn();
    attachChatPhotoToPost.mockResolvedValue({ post_id: "db1", db_post_id: "db1", added: true, media: [], photo_n: 1 });
    renderChat([post("a", "Morning light over the hills"), post("b", "Second post")], false, onAttached);

    await user.click(screen.getByRole("button", { name: "Open Photo 1" }));
    await user.click(screen.getByTestId("chat-photo-add-to-post"));
    const items = await screen.findAllByTestId("chat-photo-add-to-post-item");
    expect(items.map((i) => i.textContent)).toEqual(["Post 1 · Morning light over the hills", "Post 2 · Second post"]);
    await user.click(items[1]);

    await waitFor(() => expect(attachChatPhotoToPost).toHaveBeenCalledWith("p1", "s1", "b"));
    expect(onAttached).toHaveBeenCalledWith("b", { post_id: "db1", db_post_id: "db1", added: true, media: [], photo_n: 1 });
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Photo 1 added to post 2", undefined));
  });

  // Opened, the menu reads each post's media: the one holding this photo reads "already has it" and can't be
  // picked; after an attach the card comes into view and the toast's Show opens it.
  it("marks the post that already has the photo and brings the picked post into view", async () => {
    const user = userEvent.setup();
    const onShowPost = vi.fn();
    getPostMedia.mockImplementation(async (postId: string) => postId === "da"
      ? [{ file_name: "chat-photo-3-0a1b2c3d4e5f.jpg", status: "ready" }]
      : []);
    attachChatPhotoToPost.mockResolvedValue({ post_id: "db", db_post_id: "db", added: true, media: [], photo_n: 1 });
    renderWithAuth(
      <ChatPostsProvider enabled sessionId="s1" posts={[{ ...post("a", "One"), dbPostId: "da" }, { ...post("b", "Two"), dbPostId: "db" }]} messages={[]} busy={false} onAttached={vi.fn()} onShowPost={onShowPost}>
        <AddToPostMenu photo={{ id: "0a1b2c3d-4e5f-6789-abcd-ef0123456789", url: "https://cdn.test/x.png" }} />
      </ChatPostsProvider>,
    );
    await user.click(screen.getByTestId("chat-photo-add-to-post"));
    const items = await screen.findAllByTestId("chat-photo-add-to-post-item");
    await waitFor(() => expect(items[0]).toHaveAttribute("data-state", "has"));
    expect(items[0]).toHaveTextContent("already has it");
    expect(items[1]).not.toHaveAttribute("data-state");
    await user.click(items[1]);
    await waitFor(() => expect(attachChatPhotoToPost).toHaveBeenCalledWith("0a1b2c3d-4e5f-6789-abcd-ef0123456789", "s1", "b"));
    expect(onShowPost).toHaveBeenCalledWith("b", false);
    const [, options] = toast.success.mock.calls.at(-1) as [string, { action: { label: string; onClick: () => void } }];
    expect(options.action.label).toBe("Show");
    options.action.onClick();
    expect(onShowPost).toHaveBeenCalledWith("b", true);
  });

  // An image drawn after its turn was stopped has no chat number until the next turn: it still goes
  // on a post, and the attach gives it its number.
  it("puts on a post a photo with no number yet, and names it by the number the attach gave", async () => {
    const user = userEvent.setup();
    attachChatPhotoToPost.mockResolvedValue({ post_id: "db1", db_post_id: null, added: true, media: [], photo_n: 4 });
    renderWithAuth(
      <ChatPostsProvider enabled sessionId="s1" posts={[post("a", "One")]} messages={[]} busy={false} onAttached={vi.fn()}>
        <AddToPostMenu photo={{ id: "g7", url: "https://cdn.test/g7.png" }} />
      </ChatPostsProvider>,
    );
    // One post on the board: one "Add to post 1" press, no menu.
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("Add to post 1");
    await user.click(screen.getByTestId("chat-photo-add-to-post"));
    expect(screen.queryByTestId("chat-photo-add-to-post-item")).toBeNull();
    await waitFor(() => expect(attachChatPhotoToPost).toHaveBeenCalledWith("g7", "s1", "a"));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Photo 4 added to post 1", undefined));
  });

  it("is disabled with a reason while the agent's turn runs, and when the chat has no post", async () => {
    const user = userEvent.setup();
    const { unmount } = renderChat([post("a", "One")], true);
    await user.click(screen.getByRole("button", { name: "Open Photo 1" }));
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByTestId("chat-photo-add-to-post-reason")).toHaveAccessibleName(/Available when the agent finishes/);
    expect(screen.getByTestId("composer-media-chat")).toBeDisabled();
    expect(screen.queryByTestId("chat-photo-add-to-post-no-posts")).not.toBeInTheDocument();
    unmount();

    renderChat([]);
    await user.click(screen.getByRole("button", { name: "Open Photo 1" }));
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveAttribute("aria-disabled", "true");
    // Seen, not only in a tooltip (touch screens), and the button is described by it.
    expect(screen.getByTestId("chat-photo-add-to-post-no-posts")).toHaveTextContent("No posts in this chat yet. Ask the agent to write one.")
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveAccessibleDescription(/No posts in this chat yet/)
  });

  it("is not offered in a chat the viewer does not own", async () => {
    const user = userEvent.setup();
    renderWithAuth(
      <ChatPostsProvider enabled={false} sessionId="s1" posts={[post("a", "One")]} messages={messages} busy={false} onAttached={vi.fn()}>
        <MessageList messages={messages} />
        <ChatPhotoSourceButton postId="a" />
      </ChatPostsProvider>,
    );
    await user.click(screen.getByRole("button", { name: "Open Photo 1" }));
    expect(screen.queryByTestId("chat-photo-add-to-post")).not.toBeInTheDocument();
    expect(screen.queryByTestId("composer-media-chat")).not.toBeInTheDocument();
  });

  it("says the network's photo limit when the post is full", async () => {
    const user = userEvent.setup();
    attachChatPhotoToPost.mockRejectedValue(new ApiError(422, "X takes 4", {
      endpoint: "/api/chat-attachments/p1/attach", method: "POST",
      body: { detail: "X takes 4", code: "chat_photo_post_full", platform: "X", limit: 4 },
    }));
    renderChat([post("a", "One")]);
    await user.click(screen.getByTestId("composer-media-chat"));
    await user.click(await screen.findByRole("button", { name: "Add Photo 1" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("X takes 4 photos per post, and this post is full."));
  });

  it("says one photo, not \"1 photos\", for a one-photo network", async () => {
    const user = userEvent.setup();
    attachChatPhotoToPost.mockRejectedValue(new ApiError(422, "LinkedIn Personal takes 1", {
      endpoint: "/api/chat-attachments/p1/attach", method: "POST",
      body: { detail: "LinkedIn Personal takes 1", code: "chat_photo_post_full", platform: "LinkedIn Personal", limit: 1 },
    }));
    renderChat([post("a", "One")]);
    await user.click(screen.getByTestId("composer-media-chat"));
    await user.click(await screen.findByRole("button", { name: "Add Photo 1" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("LinkedIn Personal takes 1 photo per post, and this post is full."));
  });
});

describe("From this chat (the post card)", () => {
  beforeEach(() => { attachChatPhotoToPost.mockReset(); });

  it("offers only the chat's live photos and attaches the one clicked to this post", async () => {
    const user = userEvent.setup();
    attachChatPhotoToPost.mockResolvedValue({ post_id: "db1", db_post_id: null, added: true, media: [], photo_n: 1 });
    renderChat([post("a", "One")]);
    await user.click(screen.getByTestId("composer-media-chat"));
    expect(await screen.findAllByRole("button", { name: /^Add Photo/ })).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Add Photo 1" }));
    await waitFor(() => expect(attachChatPhotoToPost).toHaveBeenCalledWith("p1", "s1", "a"));
  });

  it("re-reads the card's media after an attach (mediaRev) and links a new shadow", () => {
    const [changed] = withAttachedPhoto([post("a", "One")], "a", { post_id: "db1", db_post_id: "db1", added: true, media: [], photo_n: 1 });
    expect(changed).toMatchObject({ dbPostId: "db1", mediaRev: 1 });
    expect(livePhotos(messages).map((p) => p.n)).toEqual([1]);
  });
});

// One post on the board — its one button says up front that it holds the photo or is full;
// the post card's picker marks the photos the post already holds.
describe("Add to post states (one post) and the picker's marks", () => {
  beforeEach(() => { attachChatPhotoToPost.mockReset(); getPostMedia.mockReset(); });
  const ID = "0a1b2c3d-4e5f-6789-abcd-ef0123456789";

  it("reads On post 1 when the card says the image is there, and after an attach", async () => {
    const user = userEvent.setup();
    getPostMedia.mockResolvedValue([]);
    const { unmount } = renderWithAuth(
      <ChatPostsProvider enabled sessionId="s1" posts={[post("a", "One")]} messages={[]} busy={false} onAttached={vi.fn()}>
        <AddToPostMenu photo={{ id: "g1", url: "https://cdn.test/g1.png" }} placedOn={["a"]} />
      </ChatPostsProvider>,
    );
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("On post 1");
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveAttribute("aria-disabled", "true");
    unmount();

    attachChatPhotoToPost.mockResolvedValue({ post_id: "db1", db_post_id: null, added: true, media: [], photo_n: 2 });
    renderWithAuth(
      <ChatPostsProvider enabled sessionId="s1" posts={[post("a", "One")]} messages={[]} busy={false} onAttached={vi.fn()}>
        <AddToPostMenu photo={{ id: "g2", url: "https://cdn.test/g2.png" }} />
      </ChatPostsProvider>,
    );
    await user.click(screen.getByTestId("chat-photo-add-to-post"));
    await waitFor(() => expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("On post 1"));
  });

  it("reads the one post's media: full, or already holding the photo", async () => {
    getPostMedia.mockResolvedValue([1, 2, 3, 4].map((n) => ({ file_name: `img-${n}.jpg`, status: "ready" })));
    const { unmount } = renderWithAuth(
      <ChatPostsProvider enabled sessionId="s1" posts={[{ ...post("a", "One"), dbPostId: "da", contentPlatform: "bluesky" }]} messages={[]} busy={false} onAttached={vi.fn()}>
        <AddToPostMenu photo={{ id: ID, url: "https://cdn.test/x.png" }} />
      </ChatPostsProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("Post 1 is full"));
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveAttribute("aria-disabled", "true");
    unmount();

    getPostMedia.mockResolvedValue([{ file_name: "chat-photo-3-0a1b2c3d4e5f.jpg", status: "ready" }]);
    renderWithAuth(
      <ChatPostsProvider enabled sessionId="s1" posts={[{ ...post("a", "One"), dbPostId: "da" }]} messages={[]} busy={false} onAttached={vi.fn()}>
        <AddToPostMenu photo={{ id: ID, url: "https://cdn.test/x.png" }} />
      </ChatPostsProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("chat-photo-add-to-post")).toHaveAttribute("data-state", "has"));
  });

  // A post that went out offered "Add to post 1" and the press failed; now it offers a new draft.
  it("offers a new draft for a post that went out, even a full one, and says where the photo went", async () => {
    const user = userEvent.setup();
    getPostMedia.mockResolvedValue([1, 2, 3, 4].map((n) => ({ file_name: `img-${n}.jpg`, status: "ready" })))
    attachChatPhotoToPost.mockResolvedValue({ post_id: "db2", db_post_id: null, added: true, media: [], photo_n: 2, new_post_id: "b", closed: "deleted" });
    const onAttached = vi.fn();
    const sent = { ...post("a", "One"), dbPostId: "da", contentPlatform: "x", placement: { state: "published" as const, at: null, connectionIds: [], postId: null, deleted: true } };
    renderWithAuth(
      <ChatPostsProvider enabled sessionId="s1" posts={[sent]} messages={[]} busy={false} onAttached={onAttached}>
        <AddToPostMenu photo={{ id: ID, url: "https://cdn.test/x.png" }} />
      </ChatPostsProvider>,
    );
    const button = screen.getByTestId("chat-photo-add-to-post");
    await waitFor(() => expect(getPostMedia).toHaveBeenCalled());
    expect(button).toHaveTextContent("New draft with this image");
    expect(button).toBeEnabled();
    await user.click(button);
    await waitFor(() => expect(attachChatPhotoToPost).toHaveBeenCalledWith(ID, "s1", "a"));
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith(
      "Post 1 was deleted from X, so photo 2 went on post 2, a new draft", undefined));
    expect(withAttachedPhoto([sent], "a", onAttached.mock.calls[0][1])).toEqual([sent]);
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("New draft with this image");
  });

  it("marks in From this chat the photo the post already holds", async () => {
    const user = userEvent.setup();
    const both: ChatMessage[] = [{ type: "user", content: "two", timestamp: TS, attachments: [photo(1, { id: ID }), photo(2)] }];
    getPostMedia.mockResolvedValue([{ file_name: "chat-photo-1-0a1b2c3d4e5f.jpg", status: "ready" }]);
    renderWithAuth(
      <ChatPostsProvider enabled sessionId="s1" posts={[{ ...post("a", "One"), dbPostId: "da" }]} messages={both} busy={false} onAttached={vi.fn()}>
        <ChatPhotoSourceButton postId="a" />
      </ChatPostsProvider>,
    );
    await user.click(screen.getByTestId("composer-media-chat"));
    const on = await screen.findByRole("button", { name: "Photo 1 is on this post" });
    expect(on).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add Photo 2" })).toBeEnabled();
  });
});

// A post holding another version of this image takes it in that one's place.
describe("another version of the image on a post", () => {
  beforeEach(() => { attachChatPhotoToPost.mockReset(); replaceWithChatPhoto.mockReset(); getPostMedia.mockReset(); toast.success.mockReset(); toast.warning.mockReset(); toast.error.mockReset(); });
  const OLD = "0a1b2c3d-4e5f-6789-abcd-ef0123456789";
  const NEW = "1a1b2c3d-4e5f-6789-abcd-ef0123456789";
  const cards = (over: Partial<ActionCard> = {}): ChatMessage[] => [{
    type: "agent", content: "", timestamp: TS,
    cards: [{ kind: "image", prompt: "a cat", chatPhotoId: NEW, photoN: 2, versions: [OLD, NEW], replacesOn: [], ...over } as ActionCard],
  }];
  const board = (n: number) => Array.from({ length: n }, (_, i) => ({ ...post(`p${i + 1}`, `Words ${i + 1}`), dbPostId: `d${i + 1}` }));
  const mount = (posts: SessionPost[], onReplaced = vi.fn(), messages = cards()) => {
    renderWithAuth(
      <ChatPostsProvider enabled sessionId="s1" posts={posts} messages={messages} busy={false} onAttached={vi.fn()} onReplaced={onReplaced}>
        <AddToPostMenu photo={{ id: NEW, n: 2, url: "https://cdn.test/x.png" }} />
      </ChatPostsProvider>,
    );
    return onReplaced;
  };
  const holdsOld = async (postId: string) => (postId === "d1" ? [{ file_name: `chat-photo-1-${OLD.replace(/-/g, "").slice(0, 12)}.jpg`, status: "uploaded" }] : []);

  it("says what it replaces and swaps that post alone; the board and cards are re-read", async () => {
    const user = userEvent.setup();
    getPostMedia.mockImplementation(holdsOld);
    const answer = { photo_n: 2, posts: [{ post_id: "p1", number: 1, replaced: 1, code: null, media: [] }] };
    replaceWithChatPhoto.mockResolvedValue(answer);
    const onReplaced = mount(board(2));
    await user.click(screen.getByTestId("chat-photo-add-to-post"));
    const items = await screen.findAllByTestId("chat-photo-add-to-post-item");
    await waitFor(() => expect(items[0]).toHaveAttribute("data-state", "swap"));
    expect(items[0]).toHaveTextContent("replaces photo 1");
    await user.click(items[0]);
    await waitFor(() => expect(replaceWithChatPhoto).toHaveBeenCalledWith(NEW, "s1", ["p1"]));
    expect(onReplaced).toHaveBeenCalledWith(answer);
    expect(attachChatPhotoToPost).not.toHaveBeenCalled();
    expect(toast.success).toHaveBeenCalledWith("Photo 2 is now on post 1", expect.anything());
    expect(withReplacedPhoto(board(2), answer as never).map((p) => p.mediaRev)).toEqual([1, undefined]);
  });

  it("one post: its button replaces, even on a full post; a post that went out takes a new draft instead", async () => {
    const user = userEvent.setup();
    getPostMedia.mockImplementation(async () => [...(await holdsOld("d1")), ...[2, 3, 4].map((n) => ({ file_name: `i${n}.jpg`, status: "uploaded" }))]);
    replaceWithChatPhoto.mockResolvedValue({ photo_n: 2, posts: [{ post_id: "p1", number: 1, replaced: 1, code: null, media: [] }] });
    mount([{ ...board(1)[0], contentPlatform: "x" }]);
    await waitFor(() => expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("Replace on post 1"));
    await user.click(screen.getByTestId("chat-photo-add-to-post"));
    await waitFor(() => expect(replaceWithChatPhoto).toHaveBeenCalledWith(NEW, "s1", ["p1"]));
  });

  it("a post that went out is never swapped: it takes a new draft", async () => {
    getPostMedia.mockImplementation(holdsOld);
    mount([{ ...board(1)[0], placement: { state: "published", connectionIds: [] } as never }]);
    await waitFor(() => expect(getPostMedia).toHaveBeenCalled());
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("New draft with this image");
  });

  it("a partial swap names the post that kept its image, a refused one why (by code)", async () => {
    const user = userEvent.setup();
    getPostMedia.mockImplementation(holdsOld);
    replaceWithChatPhoto.mockRejectedValue(new ApiError(409, "x", { code: "post_closed" } as never));
    mount(board(2));
    await user.click(screen.getByTestId("chat-photo-add-to-post"));
    const items = await screen.findAllByTestId("chat-photo-add-to-post-item");
    await waitFor(() => expect(items[0]).toHaveAttribute("data-state", "swap"));
    await user.click(items[0]);
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
  });
});

// A fresh post read wins over placement on an older card and the menu's own successful attach.
describe("attachment placement refresh", () => {
  beforeEach(() => { getPostMedia.mockReset(); attachChatPhotoToPost.mockReset(); });
  const ID = "0a1b2c3d-4e5f-6789-abcd-ef0123456789";
  it.each([false, true])("reattaches removed media without remounting (video=%s)", async (video) => {
    const user = userEvent.setup();
    const file = photo(1, { id: ID, video });
    const board = { ...post("a", "One"), dbPostId: "da" };
    getPostMedia.mockResolvedValue([{ file_name: "chat-photo-1-0a1b2c3d4e5f.mp4", status: "uploaded" }]);
    attachChatPhotoToPost.mockResolvedValue({ post_id: "da", db_post_id: "da", added: true, media: [], photo_n: 1 });
    const mount = (rev: number) => <ChatPostsProvider enabled sessionId="s1" posts={[{ ...board, mediaRev: rev }]} messages={[]} busy={false} onAttached={vi.fn()}>
      <AddToPostMenu photo={file} placedOn={["a"]} />
    </ChatPostsProvider>;
    const { rerender } = renderWithAuth(mount(0));
    await waitFor(() => expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("On post 1"));
    getPostMedia.mockResolvedValue([]);
    rerender(mount(1));
    await waitFor(() => expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("Add to post 1"));
    await user.click(screen.getByTestId("chat-photo-add-to-post"));
    await waitFor(() => expect(attachChatPhotoToPost).toHaveBeenCalledWith(ID, "s1", "a"));
  });
  it.each([false, true])("refreshes a multi-post menu when session data changes without mediaRev (video=%s)", async (video) => {
    const user = userEvent.setup();
    getPostMedia.mockResolvedValue([{ file_name: "chat-photo-1-0a1b2c3d4e5f.jpg", status: "uploaded" }]);
    const mount = () => <ChatPostsProvider enabled sessionId="s1" posts={[{ ...post("a", "One"), dbPostId: "da" }, post("b", "Two")]} messages={[]} busy={false} onAttached={vi.fn()}>
      <AddToPostMenu photo={photo(1, { id: ID, video })} placedOn={["a"]} />
    </ChatPostsProvider>;
    const { rerender } = renderWithAuth(mount());
    await user.click(screen.getByTestId("chat-photo-add-to-post"));
    await waitFor(() => expect(screen.getAllByTestId("chat-photo-add-to-post-item")[0]).toHaveAttribute("data-state", "has"));
    getPostMedia.mockResolvedValue([]);
    rerender(mount());
    await waitFor(() => expect(screen.getAllByTestId("chat-photo-add-to-post-item")[0]).not.toHaveAttribute("data-state", "has"));
  });
  it("keeps unread media disabled and retries a failed read without attaching", async () => {
    let answer!: (items: { file_name: string; status: string }[]) => void;
    getPostMedia.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    renderWithAuth(<ChatPostsProvider enabled sessionId="s1" posts={[{ ...post("a", "One"), dbPostId: "da" }]} messages={[]} busy={false} onAttached={vi.fn()}>
      <AddToPostMenu photo={photo(1, { id: ID })} />
    </ChatPostsProvider>);
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("Checking…");
    expect(screen.getByTestId("chat-photo-add-to-post")).toHaveAttribute("aria-disabled", "true");
    answer([]);
    await waitFor(() => expect(screen.getByTestId("chat-photo-add-to-post")).toBeEnabled());
  });
  it("offers a failed read retry, then restores Add to post", async () => {
    const user = userEvent.setup();
    getPostMedia.mockRejectedValueOnce(new ApiError(503, "unavailable"));
    getPostMedia.mockResolvedValue([]);
    renderWithAuth(<ChatPostsProvider enabled sessionId="s1" posts={[{ ...post("a", "One"), dbPostId: "da" }]} messages={[]} busy={false} onAttached={vi.fn()}>
      <AddToPostMenu photo={photo(1, { id: ID })} />
    </ChatPostsProvider>);
    const button = screen.getByTestId("chat-photo-add-to-post");
    await waitFor(() => expect(button).toHaveTextContent("Check again"));
    expect(button).toHaveAccessibleName("Couldn't check post media. Try again.");
    await user.click(button);
    await waitFor(() => expect(button).toHaveTextContent("Add to post 1"));
    expect(attachChatPhotoToPost).not.toHaveBeenCalled();
  });
  it("offers a video new draft even when the published post already holds it", async () => {
    const user = userEvent.setup();
    attachChatPhotoToPost.mockResolvedValue({ post_id: "db2", added: true, media: [], photo_n: 1, new_post_id: "b", closed: "published" });
    renderWithAuth(<ChatPostsProvider enabled sessionId="s1" posts={[{ ...post("a", "One"), placement: { state: "published", connectionIds: [] } as never }]} messages={[]} busy={false} onAttached={vi.fn()}>
      <AddToPostMenu photo={photo(1, { id: ID, video: true })} placedOn={["a"]} />
    </ChatPostsProvider>);
    const button = screen.getByTestId("chat-photo-add-to-post");
    expect(button).toHaveTextContent("New draft with this video");
    expect(button.querySelector(".lucide-video-plus")).toBeTruthy(); // the video with a plus, as the image one
    await user.click(button);
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Post 1 is already published, so video 1 went on post 2, a new draft", undefined));
  });
  it.each(["video", "video_offer"])("recognizes an original %s file by the card's media id", async (kind) => {
    getPostMedia.mockResolvedValue([{ id: "original-video", file_name: "generated.mp4", status: "uploaded" }]);
    const cards: ChatMessage[] = [{ type: "agent", content: "", timestamp: TS, cards: [{ kind, video: { chatAttachmentId: ID, placedOn: [{ sessionPostId: "a", mediaId: "original-video" }] } } as ActionCard] }];
    renderWithAuth(<ChatPostsProvider enabled sessionId="s1" posts={[{ ...post("a", "One"), dbPostId: "da" }]} messages={cards} busy={false} onAttached={vi.fn()}>
      <AddToPostMenu photo={photo(1, { id: ID, video: true })} />
    </ChatPostsProvider>);
    await waitFor(() => expect(screen.getByTestId("chat-photo-add-to-post")).toHaveTextContent("On post 1"));
  });

  it("keeps keyboard focus on the same trigger after attaching and blocks another send", async () => {
    const user = userEvent.setup();
    attachChatPhotoToPost.mockResolvedValue({ post_id: "da", added: true, media: [], photo_n: 1 });
    renderWithAuth(<ChatPostsProvider enabled sessionId="s1" posts={[post("a", "One")]} messages={[]} busy={false} onAttached={vi.fn()}>
      <AddToPostMenu photo={photo(1, { id: ID })} />
    </ChatPostsProvider>);
    const button = screen.getByTestId("chat-photo-add-to-post");
    button.focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(button).toHaveTextContent("On post 1"));
    expect(button).toHaveFocus();
    expect(button).toHaveAttribute("aria-disabled", "true");
    await user.keyboard("{Enter}");
    expect(attachChatPhotoToPost).toHaveBeenCalledTimes(1);
  });

});
