import { vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { PublishBatchResultsDialog } from "@/components/post/PublishBatchResultsDialog";
import { PublishFailuresDialog } from "@/components/post/PublishFailuresDialog";
import { renderWith } from "@/test/render/providers";
import { screen } from "@/test/render";
import type { PublishTaskStatus } from "@/services/publish-tasks";

const reconnectChannel = vi.hoisted(() => vi.fn());
vi.mock("@/components/connectors/reconnect", () => ({ reconnectChannel }));
beforeEach(() => reconnectChannel.mockClear());

const authFailure: PublishTaskStatus = {
  task_id: "task-1",
  publish_task_id: "publish-1",
  connection_id: "connection-1",
  status: "failed",
  platform: "threads",
  platform_username: "alice",
  error: "OAuth token expired with platform code 190",
  is_auth_error: true,
};

describe("publish authentication recovery", () => {
  it("gives immediate batch results a clear reconnect path without exposing raw auth errors", async () => {
    const onOpenChange = vi.fn();
    const user = userEvent.setup();
    renderWith(
      <PublishBatchResultsDialog
        open
        onOpenChange={onOpenChange}
        results={[authFailure]}
        onRetryFailed={() => {}}
      />,
    );

    expect(screen.getByText("Reconnect this channel, then retry.")).toBeInTheDocument();
    expect(screen.queryByText(/platform code 190/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry failed" })).toBeInTheDocument();
    // One channel: its own connect flow, here.
    await user.click(screen.getByRole("button", { name: "Reconnect" }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(reconnectChannel).toHaveBeenCalledWith({ platform: "threads", connectionId: "connection-1" }, "publish_results");
  });

  it("sends a batch with several channels to reconnect to Channels", () => {
    renderWith(
      <PublishBatchResultsDialog
        open
        onOpenChange={() => {}}
        results={[authFailure, { ...authFailure, task_id: "task-2", platform: "x", connection_id: "connection-2" }]}
        onRetryFailed={() => {}}
      />,
    );
    expect(screen.getByRole("link", { name: "Reconnect channels" })).toHaveAttribute("href", "/settings/channels");
  });

  it("keeps the durable failure recoverable after navigation or reload", async () => {
    const user = userEvent.setup();
    renderWith(
      <PublishFailuresDialog
        open
        onOpenChange={() => {}}
        groups={[{ post_id: "post-1", post_status: "draft", tasks: [authFailure] }]}
        retryingPostId={null}
        onRetry={() => {}}
        onDismiss={() => {}}
        onDismissAll={() => {}}
      />,
    );

    expect(screen.getByRole("button", { name: "Retry failed channel" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Reconnect" }));
    expect(reconnectChannel).toHaveBeenCalledWith({ platform: "threads", connectionId: "connection-1" }, "publish_failures");
  });

  it("puts Reconnect on each failed row it fixes, straight into that channel's reconnect", async () => {
    // One Reconnect per post went to the bare Channels page: six "Reconnect
    // needed" cards and nothing for the channel that failed, or — clicked on
    // that page — nothing at all.
    const onOpenChange = vi.fn();
    const bluesky: PublishTaskStatus = {
      ...authFailure,
      task_id: "task-bsky",
      platform: "bluesky",
      platform_username: "janet.bsky.social",
      is_auth_error: false,
      failure_code: "auth",
    };
    const limited: PublishTaskStatus = {
      ...authFailure,
      task_id: "task-x",
      platform: "x",
      platform_username: "bob",
      is_auth_error: false,
      failure_code: "rate_limited",
    };
    const unknownNetwork: PublishTaskStatus = { ...authFailure, task_id: "task-old", platform: "myspace" };
    const user = userEvent.setup();
    renderWith(
      <PublishFailuresDialog
        open
        onOpenChange={onOpenChange}
        groups={[{ post_id: "post-1", post_status: "draft", tasks: [bluesky, limited, unknownNetwork] }]}
        retryingPostId={null}
        onRetry={() => {}}
        onDismiss={() => {}}
        onDismissAll={() => {}}
      />,
    );

    const rows = screen.getAllByTestId("publish-failure-row");
    const linkIn = (platform: string) =>
      rows.find((row) => row.dataset.platform === platform)?.querySelector('[data-testid="publish-failure-reconnect"]');
    expect(linkIn("x")).toBeNull();
    expect(screen.getAllByTestId("publish-failure-reconnect")).toHaveLength(2);

    await user.click(linkIn("bluesky") as HTMLElement);
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(reconnectChannel).toHaveBeenCalledWith({ platform: "bluesky", connectionId: "connection-1" }, "publish_failures");
    // A network with no connect flow here: reconnectChannel sends it to Channels.
    await user.click(linkIn("myspace") as HTMLElement);
    expect(reconnectChannel).toHaveBeenLastCalledWith({ platform: "myspace", connectionId: "connection-1" }, "publish_failures");
  });
});

describe("publish failure reasons come from failure_code, never the raw error", () => {
  const exhausted: PublishTaskStatus = {
    task_id: "task-2",
    publish_task_id: "publish-2",
    connection_id: "connection-2",
    status: "failed",
    platform: "x",
    platform_username: "bob",
    // signal 7fbed5: the worker's str(exception) once reached this panel.
    error: "the JSON object must be str, bytes or bytearray, not dict",
    failure_code: "retries_exhausted",
    published_part_count: 1,
    part_count: 3,
    is_auth_error: false,
  };

  const failures = (task: PublishTaskStatus) => (
    <PublishFailuresDialog
      open
      onOpenChange={() => {}}
      groups={[{ post_id: "post-2", post_status: "draft", tasks: [task] }]}
      retryingPostId={null}
      onRetry={() => {}}
      onDismiss={() => {}}
      onDismissAll={() => {}}
    />
  );

  it("words retries_exhausted with fixed copy and the parts that went out", () => {
    renderWith(failures(exhausted));
    expect(
      screen.getByText(
        "The platform didn't respond after several tries. Retry in a few minutes. 1 of 3 parts were published.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/JSON object/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reconnect" })).not.toBeInTheDocument();
  });

  it("offers Reconnect for an auth code even while the connection still reads valid", async () => {
    // An X 403 on a media upload fails the row as auth but leaves the account unmarked.
    const user = userEvent.setup();
    renderWith(failures({ ...exhausted, failure_code: "auth", published_part_count: 0 }));
    expect(screen.getByText("Reconnect this channel, then retry.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reconnect" }));
    expect(reconnectChannel).toHaveBeenCalledWith({ platform: "x", connectionId: "connection-2" }, "publish_failures");
  });

  it("falls back to the generic line on an old row with no code", () => {
    renderWith(failures({ ...exhausted, failure_code: null }));
    expect(screen.getByText("Publishing failed")).toBeInTheDocument();
    expect(screen.queryByText(/JSON object/)).not.toBeInTheDocument();
  });

  it("words the batch results the same way", () => {
    renderWith(
      <PublishBatchResultsDialog open onOpenChange={() => {}} results={[exhausted]} onRetryFailed={() => {}} />,
    );
    expect(screen.getByText(/^The platform didn't respond after several tries\./)).toBeInTheDocument();
    expect(screen.queryByText(/JSON object/)).not.toBeInTheDocument();
  });
});

describe("a failed publish opens its post to edit it", () => {
  const failedDraft: PublishTaskStatus = { ...authFailure, is_auth_error: false, post_id: "post-1", post_status: "draft" };

  it("links the batch results to the post on the Failed tab", () => {
    const onOpenChange = vi.fn();
    renderWith(
      <PublishBatchResultsDialog open onOpenChange={onOpenChange} results={[failedDraft]} onRetryFailed={() => {}} />,
    );
    expect(screen.getByRole("link", { name: "Open post" })).toHaveAttribute(
      "href",
      "/calendar?view=list&status=failed&focus=post-1",
    );
  });

  it("offers nothing for a post no list shows (a Studio chat's hidden post)", () => {
    renderWith(
      <PublishBatchResultsDialog
        open
        onOpenChange={() => {}}
        results={[{ ...failedDraft, post_status: "session_shadow" }]}
        onRetryFailed={() => {}}
      />,
    );
    expect(screen.queryByRole("link", { name: "Open post" })).not.toBeInTheDocument();
  });
});
