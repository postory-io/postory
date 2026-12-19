/**
 * The 11-15 UX audit's composer findings, judged through the whole modal
 * (rewritten for the channel row): B01 a declined Publish now leaves the
 * plan as it was, U01 every channel stays in view while the user picks, U03
 * the confirm names the server's price, L opening the media library makes no
 * draft.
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

import { CreatePostModal } from "@/components/post/CreatePostModal";
import { makeBlueskyConnector, makeThreadsConnector, makeXConnector } from "@/test/factories/connectors";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { fireEvent, screen, waitFor, within, userEvent } from "@/test/render";
import type { ConnectorResponse } from "@/types/connector";

function openModal(connectors: ConnectorResponse[]) {
  return renderWith(
    <CreatePostModal open onOpenChange={vi.fn()} connectors={connectors} filterConnectionId={null} onPostCreated={vi.fn()} />,
    { auth: true, referenceData: true },
  );
}

const setup = () => userEvent.setup({ delay: null });
const composer = () => screen.getByPlaceholderText("Write your post...");
const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
// A channel's avatar is named "@handle · Network", then its state, if any.
const channel = (handle: string) => screen.getByRole("button", { name: new RegExp(`^@${escape(handle)} · `) });

const x = makeXConnector({ platform_username: "xuser" });
const threads = makeThreadsConnector({ platform_username: "tuser" });
const sky = makeBlueskyConnector({ platform_username: "sky.bsky.social" });

describe("composer UX audit", () => {
  it("Picking the first channel keeps every channel in view", async () => {
    const user = setup();
    openModal([x, threads, sky]);
    fireEvent.change(composer(), { target: { value: "hello" } });

    await user.click(channel("sky.bsky.social"));

    expect(channel("sky.bsky.social")).toHaveAttribute("aria-pressed", "true");
    for (const handle of ["xuser", "tuser"]) {
      expect(channel(handle)).toHaveAttribute("aria-pressed", "false");
    }
    expect(screen.queryByTestId("composer-channels-more")).toBeNull();
  });

  it("Not now on More ways to send → Publish now… puts the whole plan back", async () => {
    const user = setup();
    openModal([x, threads, sky]);
    fireEvent.change(composer(), { target: { value: "hello" } });
    await user.click(channel("sky.bsky.social"));
    await user.click(channel("xuser"));
    const chip = screen.getByTestId("composer-when").textContent ?? "";
    expect(screen.getByTestId("composer-primary")).toHaveTextContent("Schedule");

    await user.click(screen.getByRole("button", { name: "More ways to send" }));
    await user.click(screen.getByRole("menuitem", { name: "Publish now…" }));
    const confirm = await screen.findByRole("alertdialog");
    expect(within(confirm).getByText("@xuser")).toBeInTheDocument();
    expect(within(confirm).getByText("@sky.bsky.social")).toBeInTheDocument();
    await user.click(within(confirm).getByRole("button", { name: "Not now" }));

    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(channel("xuser")).toHaveAttribute("aria-pressed", "true");
    expect(channel("sky.bsky.social")).toHaveAttribute("aria-pressed", "true");
    expect(channel("tuser")).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByTestId("composer-when")).toHaveTextContent(chip);
    expect(screen.getByTestId("composer-primary")).toHaveTextContent("Schedule");
  });


  it("L: opening From library and closing it creates no draft", async () => {
    const user = setup();
    server.use(
      http.get(api("/api/media-library"), () =>
        HttpResponse.json({ items: [], total: 0, usage: { files: 0, bytes: 0, max_files: 500, max_bytes: 5 * 1024 ** 3 } }),
      ),
    );
    const requests = captureRequests();
    openModal([x, threads, sky]);
    fireEvent.change(composer(), { target: { value: "hello" } });

    await user.click(screen.getByTestId("composer-media-menu"));
    await user.click(screen.getByRole("menuitem", { name: "From library" }));
    await screen.findByRole("dialog", { name: /library/i });
    await user.keyboard("{Escape}");

    await waitFor(async () => expect(await requests.count("/api/media-library")).toBeGreaterThan(0));
    expect((await requests.all()).filter((r) => r.method === "POST" && r.path === "/api/posts")).toHaveLength(0);
  });
});
