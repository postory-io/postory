/**
 * Codex review fixes, judged on the wire: ⌘/Ctrl+Enter sends the post
 * only from the composer itself, no tag is ticked while the first
 * save makes the draft, and a single channel has its
 * own tab to customise from.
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
import { resetPostLabelsCache } from "@/components/labels/usePostLabels";
import { makeBlueskyConnector, makeXConnector } from "@/test/factories/connectors";
import { backendPost, type WirePost } from "@/test/factories/backend";
import { makePost } from "@/test/factories/posts";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { fireEvent, screen, waitFor, userEvent } from "@/test/render";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";
import { hintOf } from "@/test/support/hint";
import { stubLocation } from "@/test/fakes/browser";
import { openTikTokPreview } from "@/services/api";

function openModal(connectors: ConnectorResponse[], initialPost?: Post) {
  return renderWith(
    <CreatePostModal
      open
      onOpenChange={vi.fn()}
      connectors={connectors}
      filterConnectionId={connectors[0]?.id ?? null}
      onPostCreated={vi.fn()}
      initialPost={initialPost}
      initialScheduledPosts={initialPost ? [] : undefined}
    />,
    { auth: true, referenceData: true },
  );
}

const setup = () => userEvent.setup({ delay: null });
const channel = (handle: string) => screen.getByRole("button", { name: new RegExp(`^@${handle} · `) });
const writes = async (requests: ReturnType<typeof captureRequests>) =>
  (await requests.all()).filter((request) => request.method !== "GET");

beforeEach(() => resetPostLabelsCache());

describe("⌘/Ctrl+Enter", () => {
  it("in the assistant's box it never sends the post; in the editor it does", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "ready to go", socialConnectionId: x.id });
    openModal([x], post);
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));

    await user.click(screen.getByTestId("composer-assistant-toggle"));
    const prompt = await screen.findByPlaceholderText("Ask the assistant…");
    const requests = captureRequests();
    fireEvent.keyDown(prompt, { key: "Enter", ctrlKey: true });
    fireEvent.keyDown(prompt, { key: "Enter", metaKey: true });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(await writes(requests)).toEqual([]);

    fireEvent.keyDown(screen.getByPlaceholderText("Write your post..."), { key: "Enter", ctrlKey: true });
    await waitFor(async () => expect((await writes(requests)).length).toBeGreaterThan(0));
  });

  it("with no channel ticked it sends nothing, says why and takes the user to the channels", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    openModal([x]);
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));
    await user.click(channel("alice"));
    const editor = screen.getByPlaceholderText("Write your post...");
    await user.type(editor, "ready to go");
    const requests = captureRequests();

    fireEvent.keyDown(editor, { key: "Enter", metaKey: true });

    expect(toast.info).toHaveBeenCalledWith("Choose at least one channel above", expect.anything());
    expect(channel("alice")).toHaveFocus();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(await writes(requests)).toEqual([]);
  });
});

describe("a tag during the first save", () => {
  it("waits for the save's draft: the tags are shut while it is made, and one create is all", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    server.use(
      http.get(api("/api/post-labels"), () => HttpResponse.json({
        labels: [{ id: "l1", name: "Promo", color: "spot" }], colors: ["spot"], default_color: "spot",
      })),
      http.post(api("/api/posts"), async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        await gate;
        return HttpResponse.json(backendPost({ ...body, id: "draft-1" } as Partial<WirePost>), { status: 201 });
      }),
    );
    const requests = captureRequests();
    openModal([x]);
    fireEvent.change(screen.getByPlaceholderText("Write your post..."), { target: { value: "tag me" } });

    await user.click(screen.getByTestId("composer-save-draft"));
    // The save's create is in flight: a tag now would make a second draft.
    await waitFor(() => expect(screen.getByTestId("composer-labels")).toBeDisabled());
    await user.click(screen.getByTestId("composer-labels"));
    expect(screen.queryByRole("checkbox", { name: /Promo/ })).toBeNull();
    release();

    await waitFor(async () => {
      const creates = (await requests.matching(/\/api\/posts$/)).filter((request) => request.method === "POST");
      expect(creates).toHaveLength(1);
    });
    expect((await requests.matching(/\/labels\//))).toHaveLength(0);
  });
});

describe("one channel", () => {
  it("has its own tab with Edit only for, without a second channel", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "shared words", socialConnectionId: x.id });
    openModal([x], post);
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));

    await user.click(await screen.findByRole("tab", { name: /@alice/ }));
    await waitFor(() => expect(screen.getByRole("tab", { name: /@alice/ })).toHaveAttribute("aria-selected", "true"));
    expect(screen.getByRole("button", { name: /Edit only for @alice/ })).toBeInTheDocument();
  });
});

describe("a calendar card opens on its account's tab only when that account has its own version (D2)", () => {
  // An inherited tab is read-only, so a card that landed there could not be typed in.
  function openOnCard(connectors: ConnectorResponse[], post: Post, accountId: string) {
    return renderWith(
      <CreatePostModal
        open
        onOpenChange={vi.fn()}
        connectors={connectors}
        filterConnectionId={null}
        onPostCreated={vi.fn()}
        initialPost={post}
        initialScheduledPosts={[]}
        initialActiveConnectionId={accountId}
      />,
      { auth: true, referenceData: true },
    );
  }
  const x = makeXConnector({ platform_username: "alice" });
  const b = makeBlueskyConnector({ platform_username: "bob" });
  const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

  it("an account on the shared text opens on All channels, where typing works", async () => {
    const user = setup();
    const post = makePost({ content: "shared words", socialConnectionId: x.id, perConnectionSettings: { [b.id]: { target: true } } });
    openOnCard([x, b], post, b.id);
    await waitFor(() => expect(channel("bob")).toHaveAttribute("aria-pressed", "true"));
    await settle();
    expect(screen.getByRole("tab", { name: /All channels/ })).toHaveAttribute("aria-selected", "true");
    const editor = screen.getByDisplayValue("shared words");
    await user.type(editor, "!");
    expect(editor).toHaveValue("shared words!");
  });

  it("an account with its own version opens on its tab", async () => {
    const post = makePost({
      content: "shared words", socialConnectionId: x.id,
      perConnectionSettings: { [b.id]: { target: true, contentOverride: "bob's own words" } },
    });
    openOnCard([x, b], post, b.id);
    await waitFor(() => expect(screen.getByRole("tab", { name: /@bob/ })).toHaveAttribute("aria-selected", "true"));
    expect(screen.getByDisplayValue("bob's own words")).toBeInTheDocument();
  });

  it("a one-channel post opens on All channels", async () => {
    const post = makePost({ content: "only alice", socialConnectionId: x.id });
    openOnCard([x], post, x.id);
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));
    await settle();
    expect(screen.getByRole("tab", { name: /All channels/ })).toHaveAttribute("aria-selected", "true");
  });
});

describe("unsaved work and the browser's leave dialog (D4)", () => {
  const leave = () => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };

  it("asks before a reload only while a new post holds text, and never once the composer closes", async () => {
    const x = makeXConnector({ platform_username: "alice" });
    const view = openModal([x]);
    expect(leave()).toBe(false);
    fireEvent.change(screen.getByPlaceholderText("Write your post..."), { target: { value: "half a thought" } });
    await waitFor(() => expect(leave()).toBe(true));

    view.rerender(
      <CreatePostModal open={false} onOpenChange={vi.fn()} connectors={[x]} filterConnectionId={null} onPostCreated={vi.fn()} />,
    );
    await waitFor(() => expect(leave()).toBe(false));
  });

  it("lets the saved post leave for TikTok's confirmation without asking", async () => {
    const x = makeXConnector({ platform_username: "alice" });
    openModal([x]);
    fireEvent.change(screen.getByPlaceholderText("Write your post..."), { target: { value: "half a thought" } });
    await waitFor(() => expect(leave()).toBe(true));
    const location = stubLocation("http://localhost:3000/calendar");
    openTikTokPreview("http://localhost:3000/calendar/tiktok?post=p&account=a");
    expect(location.assign).toHaveBeenCalledWith("/calendar/tiktok?post=p&account=a");
    expect(leave()).toBe(false);
    window.dispatchEvent(new Event("pageshow"));
    expect(leave()).toBe(true);
  });
});

describe("a thread with one empty part (D12a)", () => {
  it("is one issue for two channels, and the disabled Save draft says why", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const b = makeBlueskyConnector({ platform_username: "bob" });
    openModal([x, b]);
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "true"));
    await user.click(channel("bob"));
    fireEvent.change(screen.getByPlaceholderText("Write your post..."), { target: { value: "first part" } });
    await user.click(screen.getByRole("button", { name: /Add comment \/ post/ }));

    await waitFor(() => expect(screen.getByTestId("composer-issues")).toHaveTextContent(/^1 issue$/));
    const save = screen.getByTestId("composer-save-draft");
    expect(save).toBeDisabled();
    expect(hintOf(save)).toBe("All channels: Part 2 needs text");
    expect(hintOf(screen.getByTestId("composer-primary"))).toBe("All channels: Part 2 needs text");
  });
});
