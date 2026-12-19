import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { beforeEach, expect, it, vi } from "vitest";
import { screen, waitFor, userEvent } from "@/test/render";
import { fireToastAction } from "@/test/fakes/toast";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, sessionHandlers, wirePost, wireSession } from "./chatTestKit";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => {
  setRouteParams({ id: SESSION_ID });
  vi.mocked(toast.success).mockClear();
  vi.mocked(toast.error).mockClear();
});

it("labels both history controls and offers Undo for the removed post", async () => {
  const post = wirePost("p1", { post: "A generated post", db_post_id: "shadow-1" });
  const current = wireSession({ posts: [post] });
  const removed = wireSession({ archived_posts: [post] });
  let restoredId: string | null = null;
  let mediaReads = 0;
  server.use(
    ...sessionHandlers({ session: current }).handlers,
    http.get(api("/api/posts/shadow-1/media"), () => {
      mediaReads += 1;
      return HttpResponse.json([{
        id: "media-1", public_url: "data:image/png;base64,aQ==", media_type: "image",
        mime_type: "image/png", file_size: 1, file_name: "attached-photo.png", alt_text: "A paper planner",
        status: "uploaded", position: 0, uploaded_at: "2026-01-01T00:00:00Z", expires_at: null,
      }]);
    }),
    http.delete(api(`/api/sessions/${SESSION_ID}/posts/:postId`), () => HttpResponse.json(removed)),
    http.post(api(`/api/sessions/${SESSION_ID}/posts/:postId/restore`), ({ params }) => {
      restoredId = String(params.postId);
      return HttpResponse.json(current);
    }),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  expect(await screen.findByRole("button", { name: "Post history" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /Posts \(1\)/ }));
  // An image is named by its alt text, never its file name (MediaGallery).
  expect(await screen.findAllByAltText("A paper planner")).not.toHaveLength(0);
  await waitFor(() => expect(screen.getAllByRole("button", { name: "Post history", hidden: true })).toHaveLength(2));
  await user.click((await screen.findAllByRole("button", { name: "Remove post" }))[0]);
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Post removed", expect.objectContaining({
    description: "You can restore it from Post history",
    action: expect.objectContaining({ label: "Undo" }),
  })));
  fireToastAction(vi.mocked(toast.success));
  await waitFor(() => expect(restoredId).toBe("p1"));
  await waitFor(() => expect(screen.getAllByText("A generated post").length).toBeGreaterThan(0));
  expect(await screen.findAllByAltText("A paper planner")).not.toHaveLength(0);
  expect(mediaReads).toBeGreaterThanOrEqual(2);
});

it("shows a removal failure and keeps the post visible", async () => {
  const post = wirePost("p1", { post: "Keep this post" });
  server.use(
    ...sessionHandlers({ session: wireSession({ posts: [post] }) }).handlers,
    http.delete(api(`/api/sessions/${SESSION_ID}/posts/:postId`), () =>
      HttpResponse.json({ detail: "server error" }, { status: 500 })),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click((await screen.findAllByRole("button", { name: "Remove post" }))[0]);
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Could not remove post"));
  expect(screen.getAllByText("Keep this post").length).toBeGreaterThan(0);
});

it("keeps Post history reachable after removing the last active post", async () => {
  const post = wirePost("p1", { post: "The last post" });
  server.use(
    ...sessionHandlers({ session: wireSession({ posts: [post] }) }).handlers,
    http.delete(api(`/api/sessions/${SESSION_ID}/posts/:postId`), () =>
      HttpResponse.json(wireSession({ archived_posts: [post] }))),
  );
  const user = userEvent.setup();
  renderChatPage(<PostDetailPage />);

  await user.click((await screen.findAllByRole("button", { name: "Remove post" }))[0]);
  await waitFor(() => expect(screen.queryByRole("button", { name: "Remove post" })).not.toBeInTheDocument());
  await user.click(screen.getByRole("button", { name: "Post history" }));
  expect(await screen.findByText("The last post")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Restore" })).toBeInTheDocument();
});
