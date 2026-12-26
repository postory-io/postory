/**
 * The composer's money paths: what actually reaches the wire when a
 * user schedules, edits a delivery plan or publishes.
 *
 * Every assertion is on the REAL request MSW saw (`captureRequests`), not on a
 * mocked service: the class of bug that costs a user a missed post is "we sent
 * `scheduledAt` where the API wants `scheduled_at`", and only the wire shape
 * catches it. `dispatchPublish` / `dispatchBatch` are spied at the
 * `PublishTaskContext` seam — §26 owns the publish machinery itself.
 */
import { vi } from "vitest";

// The modal is ~3.6k lines; a full mount plus a user flow runs well past the
// 5 s default. Raising it here keeps the timeout an honest failure signal.
vi.setConfig({ testTimeout: 30_000 });

// The composer reads its post's rows itself (useComposerPlanRows): here they are
// the rows each test opens it with.
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const publishSpies = vi.hoisted(() => ({
  dispatchPublish: vi.fn(async () => true),
  dispatchBatch: vi.fn(async () => true),
}));
vi.mock("@/components/PublishTaskProvider", () => ({
  usePublishTask: () => ({
    dispatchPublish: publishSpies.dispatchPublish,
    dispatchBatch: publishSpies.dispatchBatch,
    activeCount: 0,
    activeConnectionIdsByPost: {},
  }),
  PublishTaskProvider: ({ children }: { children: React.ReactNode }) => children,
  PUBLISH_BATCH_FINISHED_EVENT: "postory:publish-batch-finished",
}));

import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { ApiError } from "@/services/api";
import type { Mock } from "vitest";

import { fireToastAction } from "@/test/fakes/toast";

import { CreatePostModal } from "@/components/post/CreatePostModal";
import {
  makeXConnector,
  makeThreadsConnector,
  makeBlueskyConnector,
  expiredConnector,
} from "@/test/factories/connectors";
import { makePost, makePostSegment, makeVideoMedia } from "@/test/factories/posts";
import {
  failedScheduledPost,
  makeScheduledPost,
  remindedScheduledPost,
} from "@/test/factories/scheduling";
import { limitError, serverError } from "@/test/factories/errors";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { act, fireEvent, screen, waitFor, within, userEvent } from "@/test/render";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";
import { listPostRows } from "@/services/scheduled-posts";

/* ── harness ───────────────────────────────────────────────────────────── */

interface Props {
  connectors: ConnectorResponse[];
  initialPost?: Post;
  initialScheduledPosts?: ScheduledPost[];
  initialScheduledAt?: string;
  sessionId?: string;
  onApplyContent?: (...args: unknown[]) => Promise<void>;
}

function openModal(props: Props) {
  vi.mocked(listPostRows).mockResolvedValue([...(props.initialScheduledPosts ?? [])]);
  const onPostCreated = vi.fn();
  const onScheduledChange = vi.fn();
  const onOpenChange = vi.fn();
  const view = renderWith(
    <CreatePostModal
      open
      onOpenChange={onOpenChange}
      connectors={props.connectors}
      filterConnectionId={null}
      onPostCreated={onPostCreated}
      onScheduledChange={onScheduledChange}
      initialPost={props.initialPost}
      sessionId={props.sessionId}
      onApplyContent={props.onApplyContent}
      initialScheduledPosts={props.initialScheduledPosts}
      initialScheduledAt={props.initialScheduledAt}
    />,
    { auth: true, referenceData: true },
  );
  return { ...view, onPostCreated, onScheduledChange, onOpenChange };
}

/** The composer's own read of the post's rows (useComposerPlanRows) has landed. */
const planRead = () => act(async () => {});
const setup = () => userEvent.setup({ delay: null });
const composer = () => screen.getByPlaceholderText("Write your post...");
const primary = (name: string | RegExp) => screen.getByRole("button", { name });
type User = ReturnType<typeof setup>;

/** A channel's avatar in the row on top ("@alice · X", plus its state when it has one). */
const channel = (handle: string) =>
  screen.getByRole("button", { name: new RegExp(`^@${handle} · `) });

/** Ticks a channel (a single account comes ticked already). */
async function tick(user: User, handle: string) {
  if (channel(handle).getAttribute("aria-pressed") !== "true") await user.click(channel(handle));
}

/** The footer's date chip opens the one time, the reminder switch and the channels' rows. */
async function openWhen(user: User) {
  if (!screen.queryByTestId("composer-when-popover")) {
    await user.click(screen.getByRole("button", { name: /^When: / }));
  }
  return screen.findByTestId("composer-when-popover");
}

/** The footer's one time for every ticked channel. */
async function setWhen(user: User, hoursOut: number) {
  const slot = futureSlot(hoursOut);
  const popover = await openWhen(user);
  typeInto(within(popover).getByLabelText("Date"), slot.date);
  typeInto(within(popover).getByLabelText("Time"), slot.time);
  return slot;
}

/** "Remind me instead of auto-publishing". */
async function remindMe(user: User) {
  const popover = await openWhen(user);
  await user.click(within(popover).getByTestId("composer-when-reminder"));
}

/** "Different time per channel": each ticked channel gets its own row. */
async function perChannel(user: User) {
  const popover = await openWhen(user);
  const toggle = within(popover).getByTestId("composer-when-per-channel");
  if (toggle.getAttribute("aria-checked") !== "true") await user.click(toggle);
}

/** The split's menu: Publish now… / Add to queue / Save draft. */
async function menu(user: User, item: string | RegExp) {
  await user.click(screen.getByRole("button", { name: "More ways to send" }));
  await user.click(screen.getByRole("menuitem", { name: item }));
}

/** A version tab: "All channels" or "@handle". */
const versionTab = (name: string | RegExp) => screen.getByRole("tab", { name });

it("warns accessibly about a legacy Threads card over 500 without blocking Apply", () => {
  const post = makePost({ content: "a".repeat(532), socialConnectionPlatform: "threads" });
  openModal({ connectors: [], initialPost: post, sessionId: "studio-session", onApplyContent: async () => {} });

  expect(composer()).toHaveAttribute("aria-invalid", "true");
  expect(composer()).toHaveAttribute("aria-describedby", "composer-char-limit-warning");
  expect(screen.getByRole("status")).toHaveTextContent("Trim 32 characters");
  expect(primary("Apply changes")).toBeEnabled();
});

it("updates a thread part limit warning while editing part two", async () => {
  const threads = makeThreadsConnector({ platform_username: "writer" });
  const post = makePost({
    content: "First part",
    socialConnectionId: threads.id,
    isThread: true,
    segments: [makePostSegment({ content: "a".repeat(520) })],
  });
  openModal({ connectors: [threads], initialPost: post, initialScheduledPosts: [] });

  const second = await screen.findByPlaceholderText("Add part 2...");
  expect(screen.getByRole("status")).toHaveTextContent("Trim 20 characters");
  typeInto(second, "b".repeat(400));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  typeInto(second, "c".repeat(510));
  expect(screen.getByRole("status")).toHaveTextContent("Trim 10 characters");
});

/** Type without the per-character delay — a 40-char body costs seconds otherwise. */
function typeInto(el: HTMLElement, value: string) {
  fireEvent.change(el, { target: { value } });
}

/** A local wall-clock slot `hoursOut` in the future, on the hour. */
function futureSlot(hoursOut: number) {
  const d = new Date(Date.now() + hoursOut * 3_600_000);
  d.setMinutes(0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return {
    date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`,
    time: `${pad(d.getHours())}:${pad(d.getMinutes())}`,
    iso: d.toISOString(),
  };
}

function setRow(handle: string, hoursOut: number) {
  const slot = futureSlot(hoursOut);
  typeInto(screen.getByLabelText(`Schedule date for @${handle}`), slot.date);
  typeInto(screen.getByLabelText(`Schedule time for @${handle}`), slot.time);
  return slot;
}

beforeEach(() => {
  publishSpies.dispatchPublish.mockClear().mockResolvedValue(true);
  publishSpies.dispatchBatch.mockClear().mockResolvedValue(true);
});

/* ── I1–I5 create & schedule ───────────────────────────────────────────── */

describe("create → schedule", () => {
  it("Writes the draft, then the schedule entry, and tells both callbacks which post it was", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const requests = captureRequests();
    const { onPostCreated, onScheduledChange } = openModal({ connectors: [x] });

    typeInto(composer(), "shipping today");
    await tick(user, "alice");
    const slot = await setWhen(user, 3);
    await user.click(primary("Schedule"));

    await waitFor(async () => {
      expect(await requests.count("/api/v1/scheduled-posts/")).toBe(1);
    });
    expect(await requests.count("/api/posts")).toBe(1);
    const [scheduleReq] = await requests.matching("/api/v1/scheduled-posts/");
    const body = scheduleReq.jsonBody as {
      post_id: string;
      entries: { social_connection_id: string; scheduled_at: string }[];
      source: string;
      mode: string;
    };
    expect(body.entries).toEqual([{ social_connection_id: x.id, scheduled_at: slot.iso }]);
    expect(body.source).toBe("manual");
    expect(body.mode).toBe("auto");
    expect(onPostCreated).toHaveBeenCalledWith(body.post_id);
    expect(onScheduledChange).toHaveBeenCalledWith(body.post_id, { title: "Post scheduled!" });
    expect(toast.success).toHaveBeenCalledWith("Post scheduled!", { description: expect.any(String) });
  });

  it("names a reminder without implying automatic publication", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const { onScheduledChange } = openModal({ connectors: [x] });

    typeInto(composer(), "A post to share myself");
    await tick(user, "alice");
    await setWhen(user, 3);
    await remindMe(user);
    await user.click(primary("Set reminder"));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Reminder set", { description: expect.any(String) }));
    expect(onScheduledChange).toHaveBeenCalledWith(expect.any(String), { title: "Reminder set" });
    expect(toast.success).not.toHaveBeenCalledWith("Post scheduled!");
  });

  it("Rolls the just-created draft back when scheduling fails, so no orphan lands in the library", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    server.use(http.post(api("/api/v1/scheduled-posts/"), () => serverError()));
    const requests = captureRequests();
    openModal({ connectors: [x] });

    typeInto(composer(), "shipping today");
    await tick(user, "alice");
    await setWhen(user, 3);
    await user.click(primary("Schedule"));

    await waitFor(async () => {
      expect((await requests.all()).filter((r) => r.method === "DELETE")).toHaveLength(1);
    });
    const [del] = (await requests.all()).filter((r) => r.method === "DELETE");
    expect(del.path).toMatch(/^\/api\/posts\/[^/]+$/);
    expect(toast.error).toHaveBeenCalled();
    // The modal must survive with the user's text — losing it here is the bug.
    expect(composer()).toHaveValue("shipping today");
  });

  it("Never deletes a pre-existing draft when its schedule POST fails", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "existing draft", socialConnectionId: x.id });
    // Editing a pre-existing draft goes through handleSaveSchedule, which writes
    // via the delivery-plan PUT (/plans/:postId), not the create POST. Fail that.
    server.use(http.put(api("/api/v1/scheduled-posts/plans/:postId"), () => serverError()));
    const requests = captureRequests();
    openModal({ connectors: [x], initialPost: post, initialScheduledPosts: [] });
    await planRead();

    // The post's one account opens ticked.
    expect(channel("alice")).toHaveAttribute("aria-pressed", "true");
    await setWhen(user, 3);
    await user.click(primary("Schedule"));

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect((await requests.all()).filter((r) => r.method === "DELETE")).toEqual([]);
  });

  it("A plan-limit 429 is left to the global upgrade dialog, not double-reported as a toast", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    server.use(
      http.post(api("/api/v1/scheduled-posts/"), () => limitError("scheduled_posts_limit")),
    );
    const requests = captureRequests();
    openModal({ connectors: [x] });

    typeInto(composer(), "over the cap");
    await tick(user, "alice");
    await setWhen(user, 3);
    await user.click(primary("Schedule"));

    // The rollback still runs — only the toast is suppressed.
    await waitFor(async () => {
      expect((await requests.all()).filter((r) => r.method === "DELETE")).toHaveLength(1);
    });
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("Keeps each account's own time when three are scheduled at once", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeThreadsConnector({ platform_username: "bob" });
    const c = makeXConnector({ platform_username: "carol" });
    const requests = captureRequests();
    openModal({ connectors: [a, b, c] });

    typeInto(composer(), "everywhere at once");
    await tick(user, "alice");
    await tick(user, "bob");
    await tick(user, "carol");
    // "Different time per channel": one row each under the date chip.
    await perChannel(user);
    const sa = setRow("alice", 2);
    const sb = setRow("bob", 4);
    const sc = setRow("carol", 6);
    expect(screen.getByRole("button", { name: "When: Different times" })).toBeInTheDocument();
    await user.click(primary("Schedule"));

    await waitFor(async () => {
      expect(await requests.count("/api/v1/scheduled-posts/")).toBe(1);
    });
    const [req] = await requests.matching("/api/v1/scheduled-posts/");
    const { entries } = req.jsonBody as {
      entries: { social_connection_id: string; scheduled_at: string }[];
    };
    expect(new Map(entries.map((e) => [e.social_connection_id, e.scheduled_at]))).toEqual(
      new Map([
        [a.id, sa.iso],
        [b.id, sb.iso],
        [c.id, sc.iso],
      ]),
    );
    expect(toast.success).toHaveBeenCalledWith("Post scheduled for 3 channels!", undefined);
  });
});

/* ── I6–I11 editing an existing plan ───────────────────────────────────── */

it("Studio Apply changes writes through the session once before reading its shadow", async () => {
  const user = setup();
  const account = makeThreadsConnector({ platform_username: "writer" });
  const post = makePost({ socialConnectionId: account.id });
  const onApplyContent = vi.fn(async () => {});
  const requests = captureRequests();
  openModal({ connectors: [account], initialPost: post, sessionId: "studio-session", onApplyContent });
  await planRead();

  typeInto(composer(), "Updated Studio post");
  // Its one account comes ticked (the modal schedules); the text alone is Save draft's.
  expect(channel("writer")).toHaveAttribute("aria-pressed", "true");
  await user.click(primary("Save draft"));

  await waitFor(() => expect(onApplyContent).toHaveBeenCalledTimes(1));
  expect(onApplyContent).toHaveBeenCalledWith(
    "Updated Studio post",
    null,
    expect.any(Object),
    expect.any(Object),
    expect.objectContaining({ socialConnectionId: account.id }),
  );
  expect((await requests.all()).filter((call) => call.method === "PUT" && call.path === `/api/posts/${post.id}`)).toHaveLength(0);
});

it("Studio Apply leaves the session account unchanged when the composer has no primary account", async () => {
  const user = setup();
  const a = makeXConnector({ platform_username: "alice" });
  const b = makeThreadsConnector({ platform_username: "bob" });
  const post = makePost({ socialConnectionId: null });
  const onApplyContent = vi.fn<(...args: unknown[]) => Promise<void>>(async () => {});
  openModal({ connectors: [a, b], initialPost: post, sessionId: "studio-session", onApplyContent });

  typeInto(composer(), "Updated for two accounts");
  await user.click(primary("Apply changes"));

  await waitFor(() => expect(onApplyContent).toHaveBeenCalledTimes(1));
  expect(onApplyContent.mock.calls[0][4]).not.toHaveProperty("socialConnectionId");
});

it("Studio Apply keeps the editor open on generation conflict without a shadow write", async () => {
  const user = setup();
  const account = makeThreadsConnector({ platform_username: "writer" });
  const post = makePost({ socialConnectionId: account.id });
  const onApplyContent = vi.fn(async () => {
    throw new ApiError(409, "Generation in progress. Try again when it finishes.");
  });
  const requests = captureRequests();
  const { onOpenChange } = openModal({
    connectors: [account], initialPost: post, sessionId: "studio-session", onApplyContent,
  });

  typeInto(composer(), "Keep this edit for retry");
  await user.click(primary("Save draft"));

  await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Generation in progress. Try again when it finishes."));
  expect(onOpenChange).not.toHaveBeenCalledWith(false);
  expect((await requests.all()).filter((call) => call.method === "PUT" && call.path === `/api/posts/${post.id}`)).toHaveLength(0);
});

describe("editing a delivery plan", () => {
  it("Sends one PUT carrying the add, the retime and the removal together", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeXConnector({ platform_username: "bob" });
    const c = makeXConnector({ platform_username: "carol" });
    const post = makePost({ socialConnectionId: a.id });
    const rowA = makeScheduledPost({
      postId: post.id,
      socialConnectionId: a.id,
      scheduledAt: futureSlot(20).iso,
    });
    const rowB = makeScheduledPost({
      postId: post.id,
      socialConnectionId: b.id,
      status: "published",
    });
    const requests = captureRequests();
    openModal({
      connectors: [a, b, c],
      initialPost: post,
      initialScheduledPosts: [rowA, rowB],
    });
    await planRead();

    await tick(user, "carol");
    await openWhen(user);
    const slotA = setRow("alice", 5);
    const slotC = setRow("carol", 7);
    await user.click(primary("Update"));

    await waitFor(async () => {
      expect(await requests.count("/api/v1/scheduled-posts/plans/")).toBe(1);
    });
    const [req] = await requests.matching("/api/v1/scheduled-posts/plans/");
    expect(req.method).toBe("PUT");
    expect(req.jsonBody).toMatchObject({
      create: [{ social_connection_id: c.id, scheduled_at: slotC.iso, mode: "auto" }],
      update: [{ scheduled_post_id: rowA.id, scheduled_at: slotA.iso }],
      // @bob is already PUBLISHED. Asking the API to remove it returns 409 and
      // kills the whole save — @alice's new time and @carol's new delivery with
      // it — so a published row not picked again is simply left as history.
      remove_ids: [],
      source: "manual",
    });
  });

  it("a post already on one account goes to new ones only: its channel keeps the check without the ring, the tabs, preview and send are the new ones'", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeThreadsConnector({ platform_username: "bob" });
    const c = makeBlueskyConnector({ platform_username: "carol.bsky.social" });
    const post = makePost({
      socialConnectionId: a.id,
      perConnectionSettings: { [a.id]: { target: true, contentOverride: "What alice posted" } },
    });
    const published = makeScheduledPost({
      postId: post.id, socialConnectionId: a.id, status: "published", scheduledAt: futureSlot(-3).iso,
    });
    const requests = captureRequests();
    openModal({ connectors: [a, b, c], initialPost: post, initialScheduledPosts: [published] });
    await planRead();
    expect(channel("alice")).toHaveAttribute("aria-pressed", "false");
    expect(channel("alice")).toHaveAttribute("data-state", "published");

    await tick(user, "bob");
    await tick(user, "carol.bsky.social");
    expect(channel("alice")).toHaveAttribute("aria-pressed", "false");
    expect(screen.getAllByTestId("composer-version-tab").map((tab) => tab.getAttribute("data-version-target")))
      .toEqual([b.id, c.id]);
    expect(screen.getAllByTestId("composer-preview-account")).toHaveLength(2);

    await user.click(primary("Schedule"));
    await waitFor(async () => {
      expect(await requests.count("/api/v1/scheduled-posts/plans/")).toBe(1);
    });
    const [plan] = await requests.matching("/api/v1/scheduled-posts/plans/");
    const body = plan.jsonBody as { create: { social_connection_id: string }[]; update: unknown[]; remove_ids: string[] };
    expect(body.create.map((entry) => entry.social_connection_id).sort()).toEqual([b.id, c.id].sort());
    expect(body.update).toEqual([]);
    expect(body.remove_ids).toEqual([]);
    // It stays the post's: its account, its mark and its own text are saved as they were.
    const save = (await requests.all()).find((call) => call.method === "PUT" && call.path === `/api/posts/${post.id}`);
    const saved = save?.jsonBody as Record<string, unknown>;
    expect(saved.social_connection_id).toBe(a.id);
    expect((saved.target_connection_ids as string[]).slice().sort()).toEqual([a.id, b.id, c.id].sort());
    expect(saved.connection_content_overrides).toMatchObject({ [a.id]: "What alice posted" });
  });

  it("a channel the post already went to can be picked again: it warns, the footer's time moves it, and it goes out as a new delivery", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeThreadsConnector({ platform_username: "bob" });
    const post = makePost({ status: "archived", content: "Once more", socialConnectionId: a.id });
    const requests = captureRequests();
    openModal({
      connectors: [a, b],
      initialPost: post,
      initialScheduledPosts: [makeScheduledPost({
        postId: post.id, socialConnectionId: a.id, status: "published", scheduledAt: futureSlot(-3).iso,
      })],
    });
    await planRead();

    await user.click(channel("alice"));
    expect(channel("alice")).toHaveAttribute("aria-pressed", "true");
    expect(channel("alice")).toHaveAttribute("data-state", "published");
    expect(screen.getByTestId("composer-channels-again")).toHaveTextContent("It will be published there again");

    // A second click leaves it out: only its check stays.
    await user.click(channel("alice"));
    expect(channel("alice")).toHaveAttribute("aria-pressed", "false");
    expect(channel("alice")).toHaveAttribute("data-state", "published");
    expect(screen.queryByTestId("composer-channels-again")).toBeNull();

    await user.click(channel("alice"));
    await tick(user, "bob");
    // One time for both, though alice had her own when she was published.
    expect(primary("Schedule")).toBeEnabled();
    await user.click(primary("Schedule"));
    await waitFor(async () => {
      expect(await requests.count("/api/v1/scheduled-posts/plans/")).toBe(1);
    });
    const [plan] = await requests.matching("/api/v1/scheduled-posts/plans/");
    const body = plan.jsonBody as { create: { social_connection_id: string; scheduled_at: string }[]; update: unknown[]; remove_ids: string[] };
    expect(body.create.map((entry) => entry.social_connection_id).sort()).toEqual([a.id, b.id].sort());
    expect(new Set(body.create.map((entry) => entry.scheduled_at)).size).toBe(1);
    expect(body.update).toEqual([]);
    expect(body.remove_ids).toEqual([]);
  });

  it("a channel a Publish now reached is published there again only when picked, and the confirm says it", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeThreadsConnector({ platform_username: "bob" });
    publishSpies.dispatchBatch.mockResolvedValue(true);
    openModal({
      connectors: [a, b],
      initialPost: makePost({ status: "archived", content: "Once more", socialConnectionId: a.id, deliveredConnectionIds: [a.id] }),
      initialScheduledPosts: [],
    });
    await planRead();
    expect(channel("alice")).toHaveAttribute("aria-pressed", "false");

    await user.click(channel("alice"));
    expect(channel("alice")).toHaveAttribute("aria-pressed", "true");
    await menu(user, "Publish now…");
    const confirm = await screen.findByRole("alertdialog");
    expect(confirm).toHaveTextContent("so it will be there twice");
    const publish = within(confirm).getByRole("button", { name: "Publish now" });
    await waitFor(() => expect(publish).toBeEnabled());
    await user.click(publish);
    await waitFor(() => expect(publishSpies.dispatchBatch).toHaveBeenCalledTimes(1));
    expect((publishSpies.dispatchBatch.mock.calls as unknown[][])[0][1]).toEqual([a.id]);
  });

  it("I6b: re-timing an account that already published shows that time on the chip and schedules it AGAIN instead of 409ing", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const published = makeScheduledPost({
      postId: post.id,
      socialConnectionId: a.id,
      status: "published",
      scheduledAt: futureSlot(-40).iso,
    });
    const requests = captureRequests();
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [published] });

    const popover = await openWhen(user);
    const chip = () => screen.getByRole("button", { name: /^When: / });
    const before = chip().getAttribute("aria-label");
    const slot = setRow("alice", 6);
    await waitFor(() => expect(primary("Schedule")).toBeEnabled());
    expect(chip()).not.toHaveAccessibleName("When: Different times");
    expect(chip().getAttribute("aria-label")).not.toBe(before);
    // The popover's read-only fields show that same time, not the opening's.
    expect(within(popover).getByLabelText("Time")).toHaveValue(slot.time);
    await user.click(primary("Schedule"));

    await waitFor(async () => {
      expect(await requests.count("/api/v1/scheduled-posts/plans/")).toBe(1);
    });
    const [req] = await requests.matching("/api/v1/scheduled-posts/plans/");
    expect(req.jsonBody).toMatchObject({
      create: [{ social_connection_id: a.id, scheduled_at: slot.iso, mode: "auto" }],
      update: [],
      remove_ids: [],
    });
  });

  it("A post whose every delivery is out offers no time to pick and no live Update", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const sent = futureSlot(-3);
    const published = makeScheduledPost({
      postId: post.id, socialConnectionId: a.id, status: "published", scheduledAt: sent.iso,
    });
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [published] });

    await waitFor(() => expect(primary("Update")).toBeDisabled());
    expect(screen.getByText("Already published — nothing left to schedule", { selector: ".sr-only" })).toBeInTheDocument();
    const popover = await openWhen(user);
    // The chip and its fields read the delivery's own time, read only.
    expect(within(popover).getByLabelText("Date")).toBeDisabled();
    expect(within(popover).getByLabelText("Time")).toHaveValue(sent.time);
    expect(within(popover).queryByTestId("composer-when-reminder")).not.toBeInTheDocument();
  });

  it("A TikTok upload delivered to the inbox says so on the disabled Update", async () => {
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const inbox = makeScheduledPost({
      postId: post.id, socialConnectionId: a.id, status: "published", tiktokInbox: true,
      scheduledAt: futureSlot(-1).iso,
    });
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [inbox] });

    await waitFor(() => expect(primary("Update")).toBeDisabled());
    expect(screen.getByText("Sent to your TikTok inbox — nothing left to schedule", { selector: ".sr-only" }))
      .toBeInTheDocument();
  });

  it("An untouched delivery on a dead account does not block the other accounts' save", async () => {
    const user = setup();
    const dead = expiredConnector({ platform: "x", platform_username: "stale" });
    const healthy = makeXConnector({ platform_username: "bob" });
    const post = makePost({ socialConnectionId: dead.id });
    const deadRow = makeScheduledPost({
      postId: post.id,
      socialConnectionId: dead.id,
      status: "pending",
      scheduledAt: futureSlot(12).iso,
    });
    const healthyRow = makeScheduledPost({
      postId: post.id,
      socialConnectionId: healthy.id,
      status: "pending",
      scheduledAt: futureSlot(14).iso,
    });
    const requests = captureRequests();
    openModal({
      connectors: [dead, healthy],
      initialPost: post,
      initialScheduledPosts: [deadRow, healthyRow],
    });

    await openWhen(user);
    const slot = setRow("bob", 16);
    // @stale's delivery is untouched: no issue holds @bob's save.
    expect(screen.queryByTestId("composer-issues")).not.toBeInTheDocument();
    await user.click(primary("Update"));

    await waitFor(async () => {
      expect(await requests.count("/api/v1/scheduled-posts/plans/")).toBe(1);
    });
    const [req] = await requests.matching("/api/v1/scheduled-posts/plans/");
    expect(req.jsonBody).toMatchObject({
      create: [],
      update: [{ scheduled_post_id: healthyRow.id, scheduled_at: slot.iso }],
      remove_ids: [],
    });
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("A partial publish no longer freezes the mode of the delivery still to come", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeXConnector({ platform_username: "bob" });
    const post = makePost({ socialConnectionId: a.id });
    const publishedRow = makeScheduledPost({
      postId: post.id,
      socialConnectionId: a.id,
      status: "published",
      mode: "auto",
      scheduledAt: futureSlot(-30).iso,
    });
    const pendingRow = makeScheduledPost({
      postId: post.id,
      socialConnectionId: b.id,
      status: "pending",
      mode: "auto",
      scheduledAt: futureSlot(10).iso,
    });
    const requests = captureRequests();
    const { onScheduledChange } = openModal({
      connectors: [a, b],
      initialPost: post,
      initialScheduledPosts: [publishedRow, pendingRow],
    });

    await remindMe(user);
    await user.click(primary("Update"));

    await waitFor(async () => {
      expect(await requests.count("/api/v1/scheduled-posts/plans/")).toBe(1);
    });
    const [req] = await requests.matching("/api/v1/scheduled-posts/plans/");
    // Only the row that still has a delivery ahead of it changes mode.
    expect(req.jsonBody).toMatchObject({
      create: [],
      update: [{ scheduled_post_id: pendingRow.id, mode: "reminder" }],
      remove_ids: [],
    });
    expect(onScheduledChange).toHaveBeenCalledWith(post.id, { title: "Reminder updated" });
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("names both delivery modes when the edit actually writes an auto row and a reminder row", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeXConnector({ platform_username: "bob" });
    const post = makePost({ socialConnectionId: a.id });
    const auto = makeScheduledPost({
      postId: post.id, socialConnectionId: a.id, mode: "auto", scheduledAt: futureSlot(8).iso,
    });
    const reminder = makeScheduledPost({
      postId: post.id, socialConnectionId: b.id, mode: "reminder", scheduledAt: futureSlot(9).iso,
    });
    const requests = captureRequests();
    const { onScheduledChange } = openModal({
      connectors: [a, b], initialPost: post, initialScheduledPosts: [auto, reminder],
    });

    await openWhen(user);
    setRow("alice", 11);
    setRow("bob", 12);
    await user.click(primary("Update"));

    await waitFor(() => expect(onScheduledChange).toHaveBeenCalledWith(post.id, {
      title: "Schedule and reminder updated",
    }));
    const [req] = await requests.matching("/api/v1/scheduled-posts/plans/");
    expect(req.jsonBody).toMatchObject({
      update: [
        { scheduled_post_id: auto.id },
        { scheduled_post_id: reminder.id },
      ],
    });
  });

  it("Never rewrites a row the user did not touch (a needless reschedule loses queue position)", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeXConnector({ platform_username: "bob" });
    const post = makePost({ socialConnectionId: a.id });
    const at = futureSlot(8).iso;
    const rows = [
      makeScheduledPost({ postId: post.id, socialConnectionId: a.id, scheduledAt: at }),
      makeScheduledPost({ postId: post.id, socialConnectionId: b.id, scheduledAt: at }),
    ];
    const requests = captureRequests();
    const { onScheduledChange } = openModal({ connectors: [a, b], initialPost: post, initialScheduledPosts: rows });
    await planRead();

    typeInto(composer(), "hello world — edited");
    await user.click(primary("Update"));

    await waitFor(async () => {
      expect(
        (await requests.all()).filter((r) => r.method === "PUT" && r.path.startsWith("/api/posts/")),
      ).toHaveLength(1);
    });
    for (const call of await requests.matching("/api/v1/scheduled-posts/plans/")) {
      expect((call.jsonBody as { update: unknown[] }).update).toEqual([]);
    }
    expect(onScheduledChange).toHaveBeenCalledWith(post.id, { title: "Changes saved" });
  });

  it("Unchecking an active row asks before cancelling instead of silently dropping the delivery", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const row = makeScheduledPost({
      postId: post.id,
      socialConnectionId: a.id,
      status: "pending",
      scheduledAt: futureSlot(9).iso,
    });
    const requests = captureRequests();
    const { onOpenChange } = openModal({
      connectors: [a],
      initialPost: post,
      initialScheduledPosts: [row],
    });
    await planRead();

    await user.click(channel("alice"));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Cancel the delivery to @alice on X?")).toBeInTheDocument();
    expect(await requests.count("/api/v1/scheduled-posts/plans/")).toBe(0);

    await user.click(within(dialog).getByRole("button", { name: "Cancel delivery" }));

    await waitFor(async () => {
      expect(await requests.count(`/api/v1/scheduled-posts/${row.id}`)).toBe(1);
    });
    const [patch] = await requests.matching(`/api/v1/scheduled-posts/${row.id}`);
    expect(patch.method).toBe("PATCH");
    expect(patch.jsonBody).toMatchObject({ status: "cancelled" });
    // The active delivery is gone: the row survives as the primary account's
    // unchecked schedule candidate (you can re-schedule it), no longer checked.
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "false"));
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
  });

  it("A cancel that came too late keeps the row visible and warns it may still go live", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const row = makeScheduledPost({
      postId: post.id,
      socialConnectionId: a.id,
      status: "pending",
      scheduledAt: futureSlot(9).iso,
    });
    server.use(
      http.patch(api("/api/v1/scheduled-posts/:id"), () =>
        HttpResponse.json({
          detail: "Publishing already started; cancellation requested.",
          scheduled_post: {
            id: row.id,
            post_id: post.id,
            social_connection_id: a.id,
            user_id: "u1",
            scheduled_at: row.scheduledAt,
            status: "publishing",
            mode: "auto",
            retry_count: 0,
            failure_code: null,
            published_at: null,
            platform_post_id: null,
            platform_post_url: null,
            next_retry_at: null,
            cancel_requested_at: "2026-07-15T10:30:00Z",
            created_at: "2026-07-15T10:00:00Z",
            updated_at: "2026-07-15T10:30:00Z",
            post_content: "hello world",
            post_topic_tag: null,
            post_community_id: null,
            post_share_with_followers: true,
            post_media: [],
            social_connection_platform: "x",
            social_connection_username: "alice",
            social_connection_avatar_url: null,
          },
        }),
      ),
    );
    const { onScheduledChange } = openModal({
      connectors: [a],
      initialPost: post,
      initialScheduledPosts: [row],
    });
    await planRead();

    await user.click(channel("alice"));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancel delivery" }));

    await waitFor(() =>
      expect(toast.warning).toHaveBeenCalledWith(
        "Cancellation requested",
        expect.objectContaining({ description: expect.stringContaining("still go live") }),
      ),
    );
    // Still the post's, on its way — the delivery has NOT gone away.
    expect(channel("alice")).toHaveAttribute("data-state", "publishing");
    expect(onScheduledChange).toHaveBeenCalled();
  });

  it("A duplicate active delivery blocks every save until it is cancelled", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const at = futureSlot(9).iso;
    const rows = [
      makeScheduledPost({ postId: post.id, socialConnectionId: a.id, scheduledAt: at }),
      makeScheduledPost({ postId: post.id, socialConnectionId: a.id, scheduledAt: at }),
    ];
    const requests = captureRequests();
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: rows });

    expect(await screen.findByRole("button", { name: "1 issue" })).toBeInTheDocument();
    expect(primary("Update")).toBeDisabled();
    const popover = await openWhen(user);
    expect(within(popover).getByRole("alert")).toHaveTextContent(/more than one active delivery/i);
    expect(await requests.count("/api/v1/scheduled-posts/plans/")).toBe(0);

    await user.click(await screen.findByRole("button", { name: /Cancel extra/ }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancel delivery" }));

    await waitFor(() => expect(primary("Update")).toBeEnabled());
    expect(screen.queryByText(/more than one active delivery/i)).not.toBeInTheDocument();
  });
});

/* ── I12–I16 un-threading an existing post ─────────────────────────────── */

/**
 * Un-threading is a purely LOCAL flip (`setIsThread(false)`), and its two halves
 * fail independently:
 *   - the PUT must carry an explicit one-part `parts`. Omit the key and the
 *     server keeps `is_thread` plus its `post_segments` row — and BOTH publish
 *     paths resolve parts from the DB, so the part the user deleted still goes
 *     out, on every account, forever.
 *   - that part's media ids must be the SURVIVOR's. The single-post view reads
 *     `newPostMedia`, which the thread composer never writes to.
 * They only work together: sending part 1's ids while part 2 is the survivor
 * makes the server cascade-delete the media the user kept.
 */
describe("un-threading an existing post", () => {
  type PutBody = {
    content: string;
    parts?: { id?: string; content: string; media_ids: string[] }[];
  };

  const postPuts = async (requests: ReturnType<typeof captureRequests>) =>
    (await requests.all()).filter(
      (r) => r.method === "PUT" && r.path.startsWith("/api/posts/"),
    );

  /** The part card's trash on its rail (an emptied part goes with no question). */
  async function removePart(user: ReturnType<typeof setup>, index: number) {
    await user.click(within(screen.getAllByTestId("thread-part")[index]).getByTestId("part-remove"));
    // Dropping to one part un-threads: the composer collapses to the plain editor.
    await waitFor(() => expect(screen.queryAllByTestId("thread-part")).toHaveLength(0));
  }

  async function savedBody(requests: ReturnType<typeof captureRequests>) {
    await waitFor(async () => expect(await postPuts(requests)).toHaveLength(1));
    return (await postPuts(requests))[0].jsonBody as PutBody;
  }

  /** Edit-mode two-part thread on X, no media anywhere. */
  function openTwoPartThread() {
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({
      content: "part one",
      socialConnectionId: x.id,
      isThread: true,
      segments: [makePostSegment({ content: "part two" })],
    });
    openModal({ connectors: [x], initialPost: post, initialScheduledPosts: [] });
  }

  /** Edit-mode two-part thread; part 1 is empty, part 2 owns the oversized video. */
  function openPartTwoCarriesMedia() {
    const bluesky = makeBlueskyConnector({ platform_username: "alice" });
    // Over Bluesky's catalog cap (the lexicon's 300,000,000 bytes).
    const video = makeVideoMedia(320 * 1024 ** 2);
    const post = makePost({
      content: "",
      socialConnectionId: bluesky.id,
      isThread: true,
      segments: [makePostSegment({ content: "part two", media: [video] })],
    });
    openModal({ connectors: [bluesky], initialPost: post, initialScheduledPosts: [] });
    return { video };
  }

  it("Collapsing a thread sends one explicit part, so the server clears is_thread", async () => {
    const user = setup();
    const requests = captureRequests();
    openTwoPartThread();

    typeInto(await screen.findByPlaceholderText("Add part 2..."), "");
    await removePart(user, 1);
    await user.click(primary("Save draft"));

    const body = await savedBody(requests);
    expect(body.parts).toHaveLength(1);
    expect(body.parts?.[0].content).toBe("part one");
    expect(body.content).toBe("part one");
  });

  it("Text typed after the collapse is what gets saved, not the pre-collapse part", async () => {
    const user = setup();
    const requests = captureRequests();
    openTwoPartThread();

    typeInto(await screen.findByPlaceholderText("Add part 2..."), "");
    await removePart(user, 1);
    typeInto(composer(), "rewritten after the collapse");
    await user.click(primary("Save draft"));

    // The collapsed part is derived from the live editor state. Reading the
    // stale thread ref instead would silently discard this edit.
    const body = await savedBody(requests);
    expect(body.content).toBe("rewritten after the collapse");
    expect(body.parts?.[0].content).toBe("rewritten after the collapse");
  });

  it("The survivor's media follows it into the single post: the media guards stay armed, the save carries its ids", async () => {
    const user = setup();
    const requests = captureRequests();
    const { video } = openPartTwoCarriesMedia();

    await screen.findByPlaceholderText("Add part 2...");
    await removePart(user, 0);

    // The editor's own gallery (the preview beside it shows the media too).
    await waitFor(() =>
      expect(within(screen.getByTestId("composer-editor-pane")).getByTestId("media-item"))
        .toHaveAttribute("data-media-id", video.id),
    );
    // The pre-flight guards read the single-post media. Losing it here let a
    // video over Bluesky's cap past the composer and into a 400 at publish time: the
    // footer's issues list names it and the primary stays off.
    await user.click(await screen.findByRole("button", { name: "1 issue" }));
    expect(screen.getByTestId("composer-issue")).toHaveTextContent("Bluesky Post accepts clip.mp4 up to 286 MB.");
    expect(primary("Schedule")).toBeDisabled();
    await user.keyboard("{Escape}");

    await user.click(primary("Save draft"));
    const body = await savedBody(requests);
    expect(body.parts).toHaveLength(1);
    expect(body.parts?.[0].content).toBe("part two");
    // Part 1's (empty) ids here would cascade-delete the video the user kept.
    expect(body.parts?.[0].media_ids).toEqual([video.id]);
  });

  it("A post that was never a thread still saves with no `parts` key at all", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "single post", socialConnectionId: x.id });
    const requests = captureRequests();
    openModal({ connectors: [x], initialPost: post, initialScheduledPosts: [] });

    typeInto(composer(), "single post — edited");
    await user.click(primary("Save draft"));

    // Sending `parts` on every plain save would re-home media on rows that
    // never asked for it.
    const body = await savedBody(requests);
    expect(body).not.toHaveProperty("parts");
    expect(body.content).toBe("single post — edited");
  });
});

describe("composer dismissal safety", () => {
  it("Asks before discarding typed create content or edited post content", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const created = openModal({ connectors: [x] });

    typeInto(composer(), "do not lose this draft");
    await user.click(screen.getByRole("button", { name: "Close composer" }));

    let dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Discard post?")).toBeInTheDocument();
    expect(within(dialog).getByText("Your unsaved post will be discarded.")).toBeInTheDocument();
    expect(created.onOpenChange).not.toHaveBeenCalledWith(false);
    // The state-opened alert takes focus on its cancel, and closing it
    // returns focus to the composer's X.
    const keepEditing = within(dialog).getByRole("button", { name: "Keep editing" });
    await waitFor(() => expect(document.activeElement).toBe(keepEditing));
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Close composer" })),
    );
    created.unmount();

    const post = makePost({ content: "saved copy", socialConnectionId: x.id });
    const edited = openModal({ connectors: [x], initialPost: post, initialScheduledPosts: [] });
    typeInto(composer(), "changed copy");
    await user.click(screen.getByRole("button", { name: "Close composer" }));

    dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Discard changes?")).toBeInTheDocument();
    expect(edited.onOpenChange).not.toHaveBeenCalledWith(false);
  });

  /**
   * An approved post's send saves the edit before the
   * confirm; "Not now" then Close asked to discard an edit already saved (on a
   * scheduled post, one that goes out at its time).
   */
  function approvedReview() {
    let changed = false;
    server.use(
      http.get(api("/api/posts/:id/review-request"), () =>
        HttpResponse.json({ request: { status: "approved", changed_since: changed, decided_at: null } }),
      ),
      http.put(api("/api/posts/:id"), async ({ request, params }) => {
        changed = true;
        const body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(makePost({ id: String(params.id), content: String(body.content ?? "") }));
      }),
    );
  }

  it.each([
    ["the edit alone: Close asks nothing", false],
    ["a new time too: Close still asks about the time", true],
  ])("I17b: after the save before an approved post's confirm, %s", async (_name, retime) => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "approved copy", socialConnectionId: a.id });
    const row = makeScheduledPost({ postId: post.id, socialConnectionId: a.id, scheduledAt: futureSlot(5).iso });
    approvedReview();
    const opened = openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [row] });
    await planRead();

    typeInto(composer(), "edited copy");
    if (retime) await setWhen(user, 9);
    await user.click(primary("Update"));

    const confirm = await screen.findByTestId("client-review-confirm");
    expect(within(confirm).getByText(retime
      ? /^Your edit is saved\. The new time isn't saved yet\. Continue anyway/
      : /^Your edit is saved\. It goes out at the scheduled time\. Continue anyway/))
      .toBeInTheDocument();
    // jsdom keeps Radix's pointer lock of the stacked dialogs: plain clicks.
    fireEvent.click(within(confirm).getByRole("button", { name: "Not now" }));
    await waitFor(() => expect(screen.queryByTestId("client-review-confirm")).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Close composer", hidden: true }));
    if (retime) {
      const dialog = await screen.findByRole("alertdialog");
      expect(within(dialog).getByText("Discard changes?")).toBeInTheDocument();
      expect(opened.onOpenChange).not.toHaveBeenCalledWith(false);
    } else {
      await waitFor(() => expect(opened.onOpenChange).toHaveBeenCalledWith(false));
      expect(screen.queryByText("Discard changes?")).not.toBeInTheDocument();
    }
  });

  // A draft opens with a time the composer fills itself; the save
  // before the confirm left that time "unsaved", and Close asked to discard.
  it("An approved draft sent to the queue, Not now, closes with no discard prompt", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "approved draft", socialConnectionId: a.id });
    approvedReview();
    const opened = openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [] });
    await planRead();

    typeInto(composer(), "edited draft");
    await menu(user, "Add to queue");

    const confirm = await screen.findByTestId("client-review-confirm");
    expect(within(confirm).getByText(/^Your edit is saved\. Continue anyway/)).toBeInTheDocument();
    fireEvent.click(within(confirm).getByRole("button", { name: "Not now" }));
    await waitFor(() => expect(screen.queryByTestId("client-review-confirm")).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Close composer", hidden: true }));
    await waitFor(() => expect(opened.onOpenChange).toHaveBeenCalledWith(false));
    expect(screen.queryByText("Discard changes?")).not.toBeInTheDocument();
  });

  it("Locks every escape while a publish request is being accepted", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    let acceptPublish!: (accepted: boolean) => void;
    publishSpies.dispatchBatch.mockImplementationOnce(
      () => new Promise<boolean>((resolve) => { acceptPublish = resolve; }),
    );
    const { onOpenChange, onScheduledChange } = openModal({ connectors: [x] });

    typeInto(composer(), "publish once");
    await tick(user, "alice");
    await menu(user, "Publish now…");
    const confirm = await screen.findByRole("alertdialog");
    await user.click(within(confirm).getByRole("button", { name: "Publish now" }));

    await waitFor(() =>
      expect(document.querySelector('button[aria-label="Close composer"]')).toBeDisabled(),
    );
    expect(screen.getByTestId("composer-modal").querySelector("[inert]")).not.toBeNull();
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    acceptPublish(true);
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(onScheduledChange).not.toHaveBeenCalled();
    const onPublishSuccess = (publishSpies.dispatchBatch.mock.calls as unknown[][])[0][2] as () => void;
    onPublishSuccess();
    expect(onScheduledChange).toHaveBeenCalledExactlyOnceWith(expect.any(String), { title: "Post published", kind: "published" });
  });
});

describe("multi-account platform settings", () => {
  it("Saves a Threads topic and X Community under their own account ids", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const threads = makeThreadsConnector({ platform_username: "bob" });
    const requests = captureRequests();
    openModal({ connectors: [x, threads] });

    typeInto(composer(), "shared copy");
    await tick(user, "alice");
    await tick(user, "bob");

    await user.click(versionTab(/@bob/));
    const threadsSettings = screen.getByRole("region", {
      name: "Publishing settings for @bob",
    });
    // A collapsed block: open it (it stays open across the version tabs).
    await user.click(within(threadsSettings).getByRole("button", { expanded: false }));
    const topicInput = within(threadsSettings).getByPlaceholderText("Add a topic");
    typeInto(topicInput, "AI");
    fireEvent.keyDown(topicInput, { key: "Enter" });

    await user.click(versionTab(/@alice/));
    const xSettings = screen.getByRole("region", {
      name: "Publishing settings for @alice",
    });
    const communityInput = within(xSettings).getByPlaceholderText("Paste community URL or ID");
    typeInto(communityInput, "https://x.com/i/communities/123");
    fireEvent.keyDown(communityInput, { key: "Enter" });
    await user.click(within(xSettings).getByRole("switch", { name: "Share with followers" }));

    await user.click(primary("Save draft"));

    // Only the create itself: the modal also GETs /api/posts/<id>/repeat etc.
    const createPosts = async () =>
      (await requests.all()).filter((r) => r.method === "POST" && r.path === "/api/posts");
    await waitFor(async () => expect(await createPosts()).toHaveLength(1));
    const [request] = await createPosts();
    expect(request.jsonBody).toMatchObject({
      connection_platform_settings: {
        [threads.id]: { topic_tag: "AI", is_ghost: false },
        [x.id]: { community_id: "123", share_with_followers: false },
      },
    });
    expect(
      (request.jsonBody as { connection_platform_settings: Record<string, unknown> })
        .connection_platform_settings[threads.id],
    ).not.toHaveProperty("community_id");
    expect(
      (request.jsonBody as { connection_platform_settings: Record<string, unknown> })
        .connection_platform_settings[x.id],
    ).not.toHaveProperty("topic_tag");
  });

  it("Reopens each account with its own saved platform settings", async () => {
    const user = setup();
    const x = makeXConnector({ platform_username: "alice" });
    const threads = makeThreadsConnector({ platform_username: "bob" });
    const post = makePost({
      socialConnectionId: x.id,
      perConnectionSettings: {
        [x.id]: { communityId: "123", shareWithFollowers: false },
        [threads.id]: { topicTag: "AI", isGhost: false },
      },
    });
    const at = futureSlot(8).iso;
    const rows = [
      makeScheduledPost({ postId: post.id, socialConnectionId: x.id, scheduledAt: at }),
      makeScheduledPost({ postId: post.id, socialConnectionId: threads.id, scheduledAt: at }),
    ];
    openModal({ connectors: [x, threads], initialPost: post, initialScheduledPosts: rows });

    await user.click(await screen.findByRole("tab", { name: /@bob/ }));
    const bobSettings = screen.getByRole("region", { name: "Publishing settings for @bob" });
    // Collapsed, its header already names the saved topic.
    expect(within(bobSettings).getByRole("button", { expanded: false })).toHaveTextContent("AI");
    await user.click(within(bobSettings).getByRole("button", { expanded: false }));
    expect(
      within(screen.getByRole("region", { name: "Publishing settings for @bob" }))
        .getByRole("textbox", { name: "Topic" }),
    ).toHaveValue("AI");

    await user.click(versionTab(/@alice/));
    expect(
      within(screen.getByRole("region", { name: "Publishing settings for @alice" }))
        .getByRole("textbox", { name: "Community" }),
    ).toHaveValue("123");
    expect(screen.getByRole("switch", { name: "Share with followers" })).not.toBeChecked();
  });
});

/* ── I21–I27 per-row actions, versions and refused batches ─────────────── */

describe("row actions on an existing delivery", () => {
  it("Publish now reports that publishing STARTED, not that the post is out", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const row = makeScheduledPost({
      postId: post.id,
      socialConnectionId: a.id,
      status: "pending",
      scheduledAt: futureSlot(9).iso,
    });
    const requests = captureRequests();
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [row] });

    const popover = await openWhen(user);
    await user.click(within(popover).getByRole("button", { name: "Publish now" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Publish now" }));

    await waitFor(async () => {
      expect(await requests.count(`/api/v1/scheduled-posts/${row.id}/publish-now`)).toBe(1);
    });
    // "Post published!" here is a lie the worker can still contradict.
    expect(toast.success).toHaveBeenCalledWith("Publishing to @alice…");
  });

  it("A reminder can be marked as published or skipped without publishing anything", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const row = remindedScheduledPost({
      postId: post.id,
      socialConnectionId: a.id,
      scheduledAt: futureSlot(-2).iso,
    });
    const requests = captureRequests();
    const view = openModal({
      connectors: [a],
      initialPost: post,
      initialScheduledPosts: [row],
    });

    await user.click(within(await openWhen(user)).getByRole("button", { name: "Mark posted" }));
    let dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Mark published" }));

    await waitFor(async () => {
      expect(await requests.count(`/api/v1/scheduled-posts/${row.id}`)).toBe(1);
    });
    let [patch] = await requests.matching(`/api/v1/scheduled-posts/${row.id}`);
    expect(patch.method).toBe("PATCH");
    expect(patch.jsonBody).toMatchObject({ status: "published" });
    expect(await requests.count(`/api/v1/scheduled-posts/${row.id}/publish-now`)).toBe(0);
    view.unmount();

    const requests2 = captureRequests();
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [row] });
    await user.click(within(await openWhen(user)).getByRole("button", { name: "Skip" }));
    dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Skip this reminder?")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Skip reminder" }));

    await waitFor(async () => {
      expect(await requests2.count(`/api/v1/scheduled-posts/${row.id}`)).toBe(1);
    });
    [patch] = await requests2.matching(`/api/v1/scheduled-posts/${row.id}`);
    // A reminder nobody acted on was MISSED, not cancelled.
    expect(patch.jsonBody).toMatchObject({ status: "skipped" });
  });


  it("Dropping a half-published thread delivery warns about the live parts first", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const row = failedScheduledPost("Part 2 was rejected", {
      postId: post.id,
      socialConnectionId: a.id,
      isThread: true,
      postParts: ["one", "two", "three"],
      publishedPartCount: 1,
      scheduledAt: futureSlot(-3).iso,
    });
    const requests = captureRequests();
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [row] });

    expect(within(await openWhen(user)).getByText(/1 of 3 parts posted/i)).toBeInTheDocument();
    await user.click(channel("alice"));

    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText(/1 of 3 parts are already live/i)).toBeInTheDocument();
    // Nothing is destroyed until the plan is saved.
    expect(await requests.count(`/api/v1/scheduled-posts/${row.id}`)).toBe(0);

    await user.click(within(dialog).getByRole("button", { name: "Drop delivery" }));
    await waitFor(() => expect(channel("alice")).toHaveAttribute("aria-pressed", "false"));
  });

  it("A 409 from the plan save shows the backend's own sentence, under the text saved", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ socialConnectionId: a.id });
    const row = failedScheduledPost("Part 2 was rejected", {
      postId: post.id,
      socialConnectionId: a.id,
      publishedPartCount: 1,
      postParts: ["one", "two"],
      scheduledAt: futureSlot(-3).iso,
    });
    server.use(
      http.put(api("/api/v1/scheduled-posts/plans/:postId"), () =>
        HttpResponse.json(
          { detail: "This delivery already posted 1 of 2 parts. Keep it as a record." },
          { status: 409 },
        ),
      ),
    );
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [row] });
    await planRead();

    await user.click(channel("alice"));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Drop delivery" }));
    await user.click(primary("Update"));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Your text was saved, but the schedule wasn't",
        { description: "This delivery already posted 1 of 2 parts. Keep it as a record." },
      ),
    );
  });

  it("After a save whose text went through, Close then Discard tells the host the post changed", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "old text", socialConnectionId: a.id });
    const row = makeScheduledPost({ postId: post.id, socialConnectionId: a.id, scheduledAt: futureSlot(5).iso });
    server.use(
      http.put(api("/api/v1/scheduled-posts/plans/:postId"), () =>
        HttpResponse.json({ detail: "changed" }, { status: 409 }),
      ),
    );
    const opened = openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [row] });
    await planRead();

    typeInto(composer(), "new text");
    await setWhen(user, 9);
    await user.click(primary("Update"));
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(opened.onPostCreated).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Close composer" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Discard changes" }));

    await waitFor(() => expect(opened.onPostCreated).toHaveBeenCalledWith(post.id));
    // Not "scheduled": Studio reads it as a schedule that went
    // through (a success toast, the draft unlinked).
    expect(opened.onScheduledChange).not.toHaveBeenCalled();
    // Reported once the composer is shut, as a save that closes reports.
    expect(opened.onOpenChange.mock.invocationCallOrder.at(-1)!)
      .toBeLessThan(opened.onPostCreated.mock.invocationCallOrder[0]);
  });

  it("Discard after no save reports nothing", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ content: "old text", socialConnectionId: a.id });
    const opened = openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [] });
    await planRead();
    typeInto(composer(), "new text");
    await user.click(screen.getByRole("button", { name: "Close composer" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Discard changes" }));
    await waitFor(() => expect(opened.onOpenChange).toHaveBeenCalledWith(false));
    expect(opened.onPostCreated).not.toHaveBeenCalled();
    expect(opened.onScheduledChange).not.toHaveBeenCalled();
  });
});

describe("versions and refused batches", () => {
  it("Never sends a version for an account that is no longer connected", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({
      socialConnectionId: a.id,
      perConnectionSettings: {
        [a.id]: { contentOverride: "copy for alice" },
        "gone-connection-id": { contentOverride: "copy for a disconnected account" },
      },
    });
    const requests = captureRequests();
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [] });

    await user.click(primary("Save draft"));

    await waitFor(async () => {
      expect(
        (await requests.all()).filter(
          (r) => r.method === "PUT" && r.path.startsWith("/api/posts/"),
        ),
      ).toHaveLength(1);
    });
    const [put] = (await requests.all()).filter(
      (r) => r.method === "PUT" && r.path.startsWith("/api/posts/"),
    );
    const body = put.jsonBody as {
      connection_content_overrides: Record<string, string | null>;
    };
    expect(Object.keys(body.connection_content_overrides)).toEqual([a.id]);
    // Not even as an explicit null: a supplied id is a VALIDATED id, and naming
    // a dead one made the whole save 400 with no account named.
    expect(body.connection_content_overrides).not.toHaveProperty("gone-connection-id");
  });

  it("A one-account post with its own version shows its tab and can cross to All channels", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({
      content: "the original copy",
      socialConnectionId: a.id,
      perConnectionSettings: { [a.id]: { contentOverride: "alice-only copy" } },
    });
    const row = makeScheduledPost({
      postId: post.id,
      socialConnectionId: a.id,
      scheduledAt: futureSlot(9).iso,
    });
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [row] });

    // One channel with its own version still gets the tabs, so the editor never
    // shows a different text from the card unannounced.
    expect(await screen.findByRole("tab", { name: /@alice/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Custom text for @alice")).toBeInTheDocument();
    expect(composer()).toHaveValue("alice-only copy");

    await user.click(versionTab(/All channels/));

    expect(versionTab(/All channels/)).toHaveAttribute("aria-selected", "true");
    expect(composer()).toHaveValue("the original copy");
    // @alice's tab still marks its own text.
    expect(within(versionTab(/@alice/)).getByLabelText("Custom text")).toBeInTheDocument();
  });

  it("A THREAD version lives only in partsOverrides — its tab still crosses both ways", async () => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({
      content: "original part one",
      socialConnectionId: a.id,
      isThread: true,
      segments: [makePostSegment({ content: "original part two" })],
      perConnectionSettings: {
        [a.id]: { partsOverride: ["alice part one", "alice part two"] },
      },
    });
    const row = makeScheduledPost({
      postId: post.id,
      socialConnectionId: a.id,
      scheduledAt: futureSlot(9).iso,
    });
    openModal({ connectors: [a], initialPost: post, initialScheduledPosts: [row] });

    expect(await screen.findByRole("tab", { name: /@alice/ })).toHaveAttribute("aria-selected", "true");
    expect(composer()).toHaveValue("alice part one");

    await user.click(versionTab(/All channels/));
    expect(composer()).toHaveValue("original part one");

    // A parts-only version is invisible to contentOverrides, so the reconcile
    // effect used to pull the editor straight back to the shared text here and
    // the tab did nothing at all.
    await user.click(versionTab(/@alice/));
    expect(versionTab(/@alice/)).toHaveAttribute("aria-selected", "true");
    expect(composer()).toHaveValue("alice part one");
  });

  // I30 (the header's Clear left a half-published delivery alone) is gone with
  // that Clear: channels are unticked one at a time on their avatars,
  // and a half-published one asks before its delivery goes.

  it("A user who disconnected every account can still save the draft", async () => {
    const user = setup();
    const post = makePost({
      socialConnectionId: null,
      perConnectionSettings: {
        "gone-connection-id": { contentOverride: "copy for a disconnected account" },
      },
    });
    const requests = captureRequests();
    openModal({ connectors: [], initialPost: post, initialScheduledPosts: [] });

    typeInto(composer(), "still editable with no accounts");
    await user.click(primary("Save draft"));

    // With no connectors the lenient "not loaded yet" rule sent the dead id and
    // update_post 400d the whole save: the draft could not be saved at all.
    await waitFor(async () => {
      expect(
        (await requests.all()).filter(
          (r) => r.method === "PUT" && r.path.startsWith("/api/posts/"),
        ),
      ).toHaveLength(1);
    });
    const [put] = (await requests.all()).filter(
      (r) => r.method === "PUT" && r.path.startsWith("/api/posts/"),
    );
    const body = put.jsonBody as {
      connection_content_overrides: Record<string, string | null>;
    };
    expect(body.connection_content_overrides).toEqual({});
  });

  it("A refused Publish now keeps the post; the confirm closes, Schedule is open and Publish now… retries", async () => {
    // The scheduled-half retry toast went with the half-now, half-later plan;
    // a plain Publish now that the batch refuses keeps the post, and the
    // confirm closes so the refusal's toast is not under it.
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeXConnector({ platform_username: "bob" });
    publishSpies.dispatchBatch.mockResolvedValue(false);
    const { onOpenChange, onScheduledChange } = openModal({ connectors: [a, b] });

    typeInto(composer(), "both, now");
    await tick(user, "alice");
    await tick(user, "bob");
    await menu(user, "Publish now…");
    const confirm = await screen.findByRole("alertdialog");
    expect(confirm).toHaveTextContent("This publishes immediately to 2 selected channels.");
    await user.click(within(confirm).getByRole("button", { name: "Publish now" }));

    await waitFor(() => expect(publishSpies.dispatchBatch).toHaveBeenCalledTimes(1));
    expect((publishSpies.dispatchBatch.mock.calls as unknown[][])[0][1]).toEqual([a.id, b.id]);
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
    expect(onScheduledChange).not.toHaveBeenCalled();
    expect(composer()).toHaveValue("both, now");
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await waitFor(() => expect(primary("Schedule")).toBeEnabled());

    await menu(user, "Publish now…");
    const retry = await screen.findByRole("alertdialog");
    await user.click(within(retry).getByRole("button", { name: "Publish now" }));
    await waitFor(() => expect(publishSpies.dispatchBatch).toHaveBeenCalledTimes(2));
    expect((publishSpies.dispatchBatch.mock.calls as unknown[][])[1][1]).toEqual([a.id, b.id]);
  });

  it("A scheduled post publishes now with one confirm; what can't be sent again stays out", async () => {
    // Publish now… was off on a scheduled post. The server takes each
    // queued delivery's place with the publish, so nothing is cancelled from here.
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const b = makeThreadsConnector({ platform_username: "bob" });
    const c = makeBlueskyConnector({ platform_username: "carol" });
    publishSpies.dispatchBatch.mockResolvedValue(true);
    const requests = captureRequests();
    const post = makePost({ status: "scheduled", content: "Out now", socialConnectionId: a.id });
    openModal({
      connectors: [a, b, c],
      initialPost: post,
      initialScheduledPosts: [
        makeScheduledPost({ postId: post.id, socialConnectionId: a.id, status: "pending" }),
        makeScheduledPost({ postId: post.id, socialConnectionId: b.id, status: "pending" }),
        makeScheduledPost({ postId: post.id, socialConnectionId: c.id, status: "published" }),
      ],
    });
    await planRead();

    await menu(user, "Publish now…");
    const confirm = await screen.findByRole("alertdialog");
    expect(confirm).toHaveTextContent("This publishes immediately to 2 selected channels. The scheduled delivery is cancelled, so it goes out only once.");
    // Off until the price is read, as every publish confirm.
    const publish = within(confirm).getByRole("button", { name: "Publish now" });
    await waitFor(() => expect(publish).toBeEnabled());
    await user.click(publish);

    await waitFor(() => expect(publishSpies.dispatchBatch).toHaveBeenCalledTimes(1));
    expect([...(publishSpies.dispatchBatch.mock.calls as unknown[][])[0][1] as string[]].sort()).toEqual([a.id, b.id].sort());
    expect((await requests.all()).filter((r) => r.path.includes("/scheduled-posts") && r.method !== "GET")).toEqual([]);
  });

  it.each([
    ["the batch refuses it", () => { publishSpies.dispatchBatch.mockResolvedValue(false); }],
    ["the save before it fails", () => {
      server.use(http.put(api("/api/posts/:postId"), () => serverError(), { once: true }));
    }],
  ])("I33: a scheduled post whose Publish now is refused (%s) keeps its delivery through the next Update", async (_why, refuse) => {
    const user = setup();
    const a = makeXConnector({ platform_username: "alice" });
    const post = makePost({ status: "scheduled", content: "Tomorrow", socialConnectionId: a.id });
    refuse();
    const requests = captureRequests();
    const { onOpenChange, onScheduledChange } = openModal({
      connectors: [a],
      initialPost: post,
      initialScheduledPosts: [
        makeScheduledPost({ postId: post.id, socialConnectionId: a.id, status: "pending", scheduledAt: futureSlot(9).iso }),
      ],
    });
    await planRead();

    await menu(user, "Publish now…");
    const confirm = await screen.findByRole("alertdialog");
    // Off until the price is read, as every publish confirm.
    const publish = within(confirm).getByRole("button", { name: "Publish now" });
    await waitFor(() => expect(publish).toBeEnabled());
    await user.click(publish);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    typeInto(composer(), "Tomorrow, fixed");
    await waitFor(() => expect(primary("Update")).toBeEnabled());
    await user.click(primary("Update"));

    await waitFor(() => expect(onScheduledChange).toHaveBeenCalledWith(post.id, { title: "Changes saved" }));
    expect(await requests.matching("/api/v1/scheduled-posts/plans/")).toEqual([]);
  });

  // "signals the scheduled half when a mixed publish batch is accepted" and "calls a
  // mixed publish plus reminder a reminder" are gone: the composer has no
  // half-now, half-later plan any more — Publish now… sends every ticked channel
  // through its confirm, and Schedule schedules them all.
});
