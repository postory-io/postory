import { act, render, renderHook, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IntlProvider } from "react-intl";
import type { PropsWithChildren } from "react";
import { describe, expect, it, vi } from "vitest";

import { listConnectors } from "@/services/connectors";
import { getPost } from "@/services/posts";
import { listScheduledPosts } from "@/services/scheduled-posts";
import { toast } from "sonner";

import { useCreatePostModal } from "./useCreatePostModal";

vi.mock("@/services/connectors", () => ({ listConnectors: vi.fn() }));
vi.mock("@/services/posts", () => ({ getPost: vi.fn() }));
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn() }));
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));
vi.mock("@/components/post/CreatePostModal", () => ({
  CreatePostModal: ({
    onPostCreated,
    initialPost,
    initialScheduledPosts,
    filterConnectionId,
    initialScheduledAt,
  }: {
    onPostCreated: () => void;
    initialPost?: { id: string };
    initialScheduledPosts?: { id: string }[];
    filterConnectionId?: string | null;
    initialScheduledAt?: string;
  }) => (
    <button
      onClick={onPostCreated}
      data-rows={(initialScheduledPosts ?? []).map((row) => row.id).join(",")}
      data-connection={filterConnectionId ?? ""}
      data-at={initialScheduledAt ?? ""}
    >
      {initialPost ? `Finish edit ${initialPost.id}` : "Finish post"}
    </button>
  ),
}));

describe("useCreatePostModal", () => {
  it("loads connectors once and refreshes Home after creation", async () => {
    vi.mocked(listConnectors).mockResolvedValue({ connectors: [] });
    const onCreated = vi.fn();
    const { result } = renderHook(() => useCreatePostModal(onCreated), { wrapper: IntlWrapper });

    await act(async () => { await result.current.openCreatePost(); });
    expect(listConnectors).toHaveBeenCalledTimes(1);

    await act(async () => { await result.current.openCreatePost(); });
    expect(listConnectors).toHaveBeenCalledTimes(1);

    render(<IntlWrapper>{result.current.createPostModal}</IntlWrapper>);
    await userEvent.click(screen.getByRole("button", { name: "Finish post" }));
    expect(onCreated).toHaveBeenCalledTimes(1);
  });

  it("presets the slot's time and account (Best times → Schedule)", async () => {
    vi.mocked(listConnectors).mockResolvedValue({
      connectors: [{ id: "x-1" }, { id: "th-1" }],
    } as unknown as Awaited<ReturnType<typeof listConnectors>>);
    const { result } = renderHook(() => useCreatePostModal(), { wrapper: IntlWrapper });

    await act(async () => { await result.current.openCreatePost("2026-09-26T08:00:00Z", "x-1"); });

    render(<IntlWrapper>{result.current.createPostModal}</IntlWrapper>);
    const modal = screen.getByRole("button", { name: "Finish post" });
    expect(modal).toHaveAttribute("data-connection", "x-1");
    expect(modal).toHaveAttribute("data-at", "2026-09-26T08:00:00Z");
  });

  it("opens the composer in edit mode with the post's own schedule rows", async () => {
    vi.mocked(listConnectors).mockResolvedValue({
      connectors: [{ id: "conn-1" }],
    } as unknown as Awaited<ReturnType<typeof listConnectors>>);
    vi.mocked(getPost).mockResolvedValue({
      id: "post-1",
      socialConnectionId: "conn-1",
    } as unknown as Awaited<ReturnType<typeof getPost>>);
    vi.mocked(listScheduledPosts).mockResolvedValue({
      // A sibling row from another post must not follow the post into the modal.
      scheduledPosts: [{ id: "sp-1", postId: "post-1" }, { id: "sp-2", postId: "other" }],
    } as unknown as Awaited<ReturnType<typeof listScheduledPosts>>);
    const onChanged = vi.fn();
    const { result } = renderHook(() => useCreatePostModal(onChanged), { wrapper: IntlWrapper });

    await act(async () => { await result.current.openEditPost("post-1", "conn-1"); });

    expect(listScheduledPosts).toHaveBeenCalledWith({ postId: "post-1" });
    render(<IntlWrapper>{result.current.createPostModal}</IntlWrapper>);
    const modal = screen.getByRole("button", { name: "Finish edit post-1" });
    expect(modal).toHaveAttribute("data-rows", "sp-1");
    await userEvent.click(modal);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("shows an error and rejects when connector loading fails", async () => {
    const failure = new Error("offline");
    vi.mocked(listConnectors).mockRejectedValue(failure);
    const { result } = renderHook(() => useCreatePostModal(), { wrapper: IntlWrapper });

    await act(async () => {
      await expect(result.current.openCreatePost()).rejects.toBe(failure);
    });
    expect(toast.error).toHaveBeenCalledWith(
      "Couldn’t prepare the post composer. Please try again.",
    );
  });
});

function IntlWrapper({ children }: PropsWithChildren) {
  return <IntlProvider locale="en">{children}</IntlProvider>;
}
