/** The chat post card's media control, the composer's "Media ▾". */
import { describe, expect, it, vi } from "vitest";

import { renderWithAuth } from "@/test/render/auth";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { backendIso } from "@/test/support/time";
import type { ChatMessage, ChatPhoto, SessionPost } from "@/types/session";
import { ChatPostsProvider } from "@/components/chat/attachments/ChatPostsContext";
import { PostCardMediaMenu } from "./PostCardMediaMenu";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@/services/chatPhotoAttach", () => ({ attachChatPhotoToPost: vi.fn() }));
vi.mock("@/services/media", () => ({ getPostMedia: vi.fn(async () => []) }));
vi.mock("@/components/post/MediaLibraryButton", () => ({ MediaLibraryButton: () => null }));

const TS = backendIso();
const photo: ChatPhoto = { id: "p1", n: 1, url: "https://cdn.test/p1.jpg", width: 4, height: 3, expired: false };
const post: SessionPost = {
  id: "a", post: "One", parts: null, isThread: false, createdAt: TS, updatedAt: TS, archivedAt: null, parentId: null,
  model: null, dbPostId: null, topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
  socialConnectionId: null,
};
const messages: ChatMessage[] = [{ type: "user", content: "caption this", timestamp: TS, attachments: [photo] }];

function renderMenu(media: { id: string; status: string; mediaType?: string }[] = [], uploads: { id: string; status: string }[] = [], chat = messages, targets = ["x"]) {
  const mediaUpload = {
    media, uploads, maxMedia: 4, isCreatingShadow: false, addFiles: vi.fn(), resolvedDbPostId: null,
    ensureShadowPost: vi.fn(), appendMedia: vi.fn(),
  } as unknown as Parameters<typeof PostCardMediaMenu>[0]["mediaUpload"];
  return renderWithAuth(
    <ChatPostsProvider enabled sessionId="s1" posts={[post]} messages={chat} busy={false} onAttached={vi.fn()}>
      <PostCardMediaMenu mediaUpload={mediaUpload} mediaTargets={targets} sessionId="s1" postId="a" isProcessing={false} isGhost={false} />
    </ChatPostsProvider>,
  );
}

describe("Add media ▾", () => {
  // The picker opened while the menu still held the focus was shut at once by the menu's closing.
  it("opens From this chat's picker once the menu has closed, and it stays open", async () => {
    const user = userEvent.setup();
    renderMenu();
    await user.click(screen.getByTestId("composer-media-menu"));
    await user.click(await screen.findByTestId("composer-media-chat"));
    expect(await screen.findByTestId("post-card-chat-photos-picker")).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getByTestId("post-card-chat-photos-picker")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add Photo 1" })).toBeInTheDocument();
  });

  // A video came as a broken picture named "Photo 2".
  it("shows a chat's video as a video, by its name", async () => {
    const user = userEvent.setup();
    renderMenu([], [], [{ ...messages[0], attachments: [photo, { ...photo, id: "v2", n: 2, url: "https://cdn.test/v2.mp4", video: true }] }]);
    await user.click(screen.getByTestId("composer-media-menu"));
    await user.click(await screen.findByTestId("composer-media-chat"));
    const video = await screen.findByRole("button", { name: "Add Video 2" });
    expect(within(video).getByTestId("chat-video-thumb")).toBeInTheDocument();
    expect(within(video).queryByRole("img")).toBeNull();
  });

  it("offers nothing from a chat with no media", async () => {
    const user = userEvent.setup();
    renderMenu([], [], [{ ...messages[0], attachments: [] }]);
    await user.click(screen.getByTestId("composer-media-menu"));
    expect(await screen.findByTestId("composer-media-upload")).toBeInTheDocument();
    expect(screen.queryByTestId("composer-media-chat")).toBeNull();
  });

  // One label with the composer's: "Media", its count beside it.
  it("says Media with the card's count beside it", async () => {
    renderMenu([{ id: "m1", status: "ready" }, { id: "m2", status: "ready" }]);
    const trigger = screen.getByTestId("composer-media-menu");
    await waitFor(() => expect(trigger).toHaveTextContent("Media2/4"));
    expect(trigger).toHaveAccessibleName("Media 2/4");
  });

  // An audio file goes alone where the network takes one: Mastodon "1/1", not "1/4".
  it("counts a post holding audio against its network's audio cap", async () => {
    const user = userEvent.setup();
    renderMenu([{ id: "a1", status: "ready", mediaType: "audio" }], [], messages, ["mastodon"]);
    const trigger = screen.getByTestId("composer-media-menu");
    await waitFor(() => expect(trigger).toHaveTextContent("1/1"));
    await user.click(trigger);
    expect(await screen.findByTestId("composer-media-upload")).toHaveAttribute("data-disabled");
  });

  it("keeps the cap where the network takes no audio, or the post holds none", async () => {
    const { unmount } = renderMenu([{ id: "a1", status: "ready", mediaType: "audio" }]);
    await waitFor(() => expect(screen.getByTestId("composer-media-menu")).toHaveTextContent("1/4"));
    unmount();
    renderMenu([{ id: "m1", status: "ready", mediaType: "image" }], [], messages, ["mastodon"]);
    await waitFor(() => expect(screen.getByTestId("composer-media-menu")).toHaveTextContent("1/4"));
  });

  // A failed tile holds no file: 3 files and a failed tile leave one place.
  it("leaves a failed upload's place free, an uploading one taken", async () => {
    const user = userEvent.setup();
    const three = [{ id: "m1", status: "ready" }, { id: "m2", status: "ready" }, { id: "m3", status: "ready" }];
    const { unmount } = renderMenu(three, [{ id: "u1", status: "error" }]);
    await user.click(screen.getByTestId("composer-media-menu"));
    expect(await screen.findByTestId("composer-media-upload")).not.toHaveAttribute("data-disabled");
    unmount();
    renderMenu(three, [{ id: "u2", status: "uploading" }]);
    await user.click(screen.getByTestId("composer-media-menu"));
    expect(await screen.findByTestId("composer-media-upload")).toHaveAttribute("data-disabled");
  });
});
