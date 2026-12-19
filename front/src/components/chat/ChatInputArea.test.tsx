/**
 * The selection chip and the selected-post placeholder count only a post on the
 * board: a selection the board does not hold (the post Recreate is replacing, an
 * archived id) shows no "Post 0" chip and the normal placeholder.
 * Several ticked posts are one chip and the composer's Recreate… names them.
 */
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders, screen } from "@/test/render";
import type { ChatInputStateResult } from "@/hooks/useChatInputState";
import type { SessionPost } from "@/types/session";

import { ChatInputArea, composerRecreateTarget } from "./ChatInputArea";

// The composer itself is not under test: it stands in as a textarea showing its placeholder.
vi.mock("@/components/chat/ChatInput", () => ({
  ChatInput: ({ placeholder, hideQuickActions }: { placeholder?: string; hideQuickActions?: boolean }) => (
    <textarea placeholder={placeholder} data-quick-actions={hideQuickActions ? "hidden" : "shown"} />
  ),
}));

const posts = [{ id: "p1" }, { id: "p2" }, { id: "p3" }] as SessionPost[];

function mount(selected: string | string[] | null, board: SessionPost[] = posts) {
  return renderWithProviders(
    <ChatInputArea
      selectedPostIds={selected === null ? [] : typeof selected === "string" ? [selected] : selected}
      posts={board}
      onClearSelection={vi.fn()}
      chatInputState={{} as ChatInputStateResult}
      chatMessage=""
      setChatMessage={vi.fn()}
      onSubmit={vi.fn()}
    />,
  );
}

describe("ChatInputArea selection", () => {
  it("numbers a selected post on the board and says the instructions apply to it", () => {
    mount("p2");
    expect(screen.getByText("Post 2")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveAttribute(
      "placeholder",
      "Applies to the selected post unless you name another",
    );
  });

  it("shows no chip and the normal placeholder for a selection off the board", () => {
    mount("archived-or-replaced");
    expect(screen.queryByText(/^Post \d+$/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Deselect post" })).not.toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveAttribute(
      "placeholder",
      "Ask to refine, rewrite, or generate a new post...",
    );
  });

  it("shows no chip with nothing selected", () => {
    mount(null);
    expect(screen.queryByRole("button", { name: "Deselect post" })).not.toBeInTheDocument();
  });

  it("shows several ticked posts as one chip in board order, the placeholder in the plural", () => {
    mount(["p3", "p1"]);
    expect(screen.getByText("Posts 1, 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Clear selection" })).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveAttribute(
      "placeholder",
      "Applies to the selected posts unless you name another",
    );
  });
});

describe("composerRecreateTarget", () => {
  it("is the one ticked post, the ticked posts' numbers, the board's only post, else every post", () => {
    expect(composerRecreateTarget(["p2"], posts)).toEqual({ postId: "p2", postNumber: 2 });
    expect(composerRecreateTarget(["p3", "p1"], posts)).toEqual({ postId: null, postNumber: 0, postNumbers: [1, 3] });
    expect(composerRecreateTarget([], [posts[0]])).toEqual({ postId: "p1", postNumber: 1 });
    expect(composerRecreateTarget([], posts)).toEqual({ postId: null, postNumber: 0 });
  });
});

describe("ChatInputArea quick actions", () => {
  it("shows the post quick actions only while the board has a post", () => {
    const { unmount } = mount(null, []);
    expect(screen.getByRole("textbox")).toHaveAttribute("data-quick-actions", "hidden");
    unmount();
    mount(null);
    expect(screen.getByRole("textbox")).toHaveAttribute("data-quick-actions", "shown");
  });
});
