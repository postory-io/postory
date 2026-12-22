import { describe, expect, it } from "vitest";

import { bandMedia } from "./bandMedia";
import {
  bandValues,
  boardEmpty,
  boardShows,
  isHidden,
  linkRange,
  partRange,
  pickBoard,
  type BandFacts,
  type Board,
} from "./board";
import { CATALOG, orderEntries, PANEL_TASKS, VERIFY_ITEM, type BoardItem, type PanelTask } from "./catalog";
import { hiddenKeys, seenKeys } from "./flags";
import { TRY_STEPS } from "./trySteps";
import { offeredNetworks } from "./offeredNetworks";
import { nextSetupStep, setupFinished, setupProgress, setupSteps, skippedSteps, STEP_TEXT, type HomeSetup } from "./setupSteps";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalogWithout } from "@/test/factories/networks";

const DAY = 86_400_000;
/** The day the test catalogue's launch went live (the real catalogue has none now). */
const LAUNCH_DAY = "2026-11-18";
const LAUNCH = Date.parse(LAUNCH_DAY);
/** Two days after it: the launch wears "New". */
const NOW = LAUNCH + 2 * DAY + DAY / 2;
/** Long after it: nothing is new. */
const LATER = LAUNCH + 60 * DAY;
const ago = (days: number) => new Date(NOW - days * DAY).toISOString();

const NOTHING: HomeSetup = {
  account_connected: false,
  connected_platforms: [],
  voice_ready: false,
  voice_connection_id: null,
  ai_connected: false,
  first_post: false,
  key_pending: false,
  signup_method: "email",
  studio_scheduled: false,
  studio_link_used: false,
  studio_image_made: false,
  studio_video_made: false,
  character_made: false,
};

function facts(over: Omit<Partial<BandFacts>, "setup"> & { setup?: Partial<HomeSetup> | null } = {}): BandFacts {
  const { setup, ...rest } = over;
  return {
    now: NOW,
    verified: true,
    setupDone: false,
    hidden: new Map(),
    seen: new Map(),
    approvals: [],
    ...rest,
    setup: setup === null ? null : { ...NOTHING, ...setup },
  };
}

const ACCOUNT = { account_connected: true, connected_platforms: ["x"] };
/** One network, a first post: "Add another network" is theirs. */
const POSTED = { ...ACCOUNT, first_post: true };
/** Setup done, on two networks. */
const DONE = { ...POSTED, ai_connected: true, connected_platforms: ["x", "threads"] };
const TRIED = {
  studio_scheduled: true,
  studio_link_used: true,
  studio_image_made: true,
  studio_video_made: true,
  character_made: true,
};
const hidden = (...keys: [string, number | null][]) => new Map(keys);

/**
 * The board's rules for what the real catalogue no longer holds (its try items went to "Try Postory" on 12-08, it has
 * no launch): a catalogue of the test's own, passed to `pickBoard` as a launch is.
 */
const tryItem = (id: string, over: Partial<BoardItem> = {}): BoardItem => ({
  id,
  kind: "try",
  block: "try-this",
  lead: true,
  title: { id: `t.${id}`, defaultMessage: id },
  line: { id: `l.${id}`, defaultMessage: id },
  tileLine: { id: `tile.${id}`, defaultMessage: id },
  media: "link-thread",
  cta: { kind: "prompt", prompt: { id: `p.${id}`, defaultMessage: `Turn my video into a thread: https://youtube.com/watch?v=… (${id})` }, select: "link" },
  art: { photo: "/images/app/showcase/weeknight-pasta.webp", badge: "video" },
  when: (f) => f.setup?.account_connected === true,
  done: (f) => f.setup?.studio_link_used === true,
  dismissKey: `try_${id}`,
  ...over,
});
/** Two try items: the first leads past setup, the second is a cell before the first post, a tile after it. */
const TRY_ITEMS = [tryItem("try-one"), tryItem("try-two", { media: "agent" })];
/** A launch of the last 30 days at NOW: it leads past setup with its "New" pill. */
const LAUNCH_ITEM: BoardItem = {
  id: "launch",
  kind: "new",
  block: "new",
  lead: true,
  addedAt: LAUNCH_DAY,
  title: { id: "t.launch", defaultMessage: "launch" },
  line: { id: "l.launch", defaultMessage: "launch" },
  media: "claude",
  cta: { kind: "link", href: "/x", label: { id: "c", defaultMessage: "c" } },
  dismissKey: "new_launch",
};
const WITH_TRIES = [...TRY_ITEMS, ...CATALOG];
/** A second agent task (the gallery's a1, for anyone): with a6, "Ask the agent" has its two cells. */
const A1: PanelTask = { id: "a1", title: { id: "t.a1", defaultMessage: "a1" }, art: "plan" };
const TWO_TASKS = [...PANEL_TASKS, A1];
/** The steps "Try Postory" still has open for a setup read: every one not made before. */
const openFor = (setup: Partial<HomeSetup>) => TRY_STEPS.filter((s) => !s.made?.({ ...NOTHING, ...setup })).map((s) => s.id);

const rows = (b: Board) => b.panel?.rows.map((r) => r.id) ?? null;
const tiles = (b: Board) => b.tiles.map((t) => t.id);
const creates = (b: Board) => b.tries.open.map((s) => s.id);
/** Every "Try Postory" step, in the order a user walks them. */
const ALL_CREATES = TRY_STEPS.map((s) => s.id);
/** Every place the board shows an item. */
const everywhere = (b: Board) => [b.lead?.id, ...(rows(b) ?? []), ...tiles(b), ...creates(b)];

describe("the setup steps", () => {
  it("goes account, first post (both needed), then the AI app and the writing style (both optional)", () => {
    const steps = setupSteps({ ...NOTHING, account_connected: true });
    expect(steps.map((s) => [s.id, s.done, s.optional])).toEqual([
      ["connect", true, false],
      ["post", false, false],
      ["ai", false, true],
      ["voice", false, true],
    ]);
    expect(nextSetupStep(steps)).toBe("post");
  });

  it("counts only completed steps, omitting skips; finished only when each is one or the other", () => {
    const posted = setupSteps({ ...NOTHING, ...DONE });
    // The three old steps done, the style open: 3 of 4, the style next.
    expect(setupProgress(posted)).toMatchObject({ done: 3, total: 4, next: "voice", finished: false });
    const skipped = setupSteps({ ...NOTHING, ...DONE }, new Set(["voice"]));
    expect(setupProgress(skipped)).toMatchObject({ done: 3, total: 3, next: null, finished: true });
    expect(setupFinished(setupSteps({ ...NOTHING, ...DONE, voice_ready: true }))).toBe(true);
    // A needed step is never skipped: an account and a post must be done.
    const both = setupSteps(NOTHING, new Set(["connect", "post", "ai", "voice"]));
    expect(both.map((s) => s.skipped)).toEqual([false, false, true, true]);
    expect(setupProgress(both)).toMatchObject({ done: 0, total: 2, next: "connect", finished: false });
  });

  it("marks next the first needed step open, else the first optional one neither done nor skipped", () => {
    const ai = setupSteps({ ...NOTHING, ...POSTED });
    expect(nextSetupStep(ai)).toBe("ai");
    expect(nextSetupStep(setupSteps({ ...NOTHING, ...POSTED }, new Set(["ai"])))).toBe("voice");
  });

  it("shows a skipped step done once it is done", () => {
    const steps = setupSteps({ ...NOTHING, ...DONE }, new Set(["ai"]));
    expect(steps.find((s) => s.id === "ai")).toMatchObject({ done: true, skipped: false });
  });

  it("blocks the writing style until an account is connected", () => {
    expect(setupSteps(NOTHING).find((s) => s.id === "voice")?.blocked).toBe(true);
    expect(setupSteps({ ...NOTHING, ...ACCOUNT }).find((s) => s.id === "voice")?.blocked).toBe(false);
  });

  it("reads the skips from the checklist: the AI app under connect_ai, the style under writing_style", () => {
    expect([...skippedSteps({ connect_ai: "skipped", writing_style: "skipped", first_post: "skipped" })]).toEqual(["ai", "voice"]);
    expect([...skippedSteps({ connect_ai: "done" })]).toEqual([]);
    expect([...skippedSteps(null)]).toEqual([]);
  });

});

describe("the board, row by row of the plan", () => {
  it("an unconfirmed email: Confirm your email leads with no Hide, the steps as a preview", () => {
    const board = pickBoard(facts({ verified: false, setup: null }));
    expect(board.lead).toMatchObject({ id: "verify", block: "setup", cta: { kind: "action", action: "resend_verification" } });
    expect(board.lead?.dismissKey).toBeUndefined();
    // Its own eyebrow, not the kind's "Get Postory ready", which heads the checklist beside it.
    expect(board.lead?.eyebrow).toEqual({ label: VERIFY_ITEM.eyebrow });
    expect(VERIFY_ITEM.eyebrow?.defaultMessage).toBe("Before you start");
    expect(board.panel).toMatchObject({ kind: "checklist", done: 0, total: 4, dismissKey: null });
    expect(rows(board)).toEqual(["connect", "post", "ai", "voice"]);
    // A preview has nothing to skip.
    expect(board.panel?.rows.every((r) => r.step?.skippable === false)).toBe(true);
    expect(board.panel?.rows.every((r) => r.cta === null && !r.step?.done && !r.step?.next)).toBe(true);
    // Nothing else is theirs before it (no filler tiles advertising the nav).
    expect(tiles(board)).toEqual([]);
    expect(board.strips).toEqual([]);
  });

  it("setup open, no account: the connect step leads with its Hide, the checklist at 0 of 4", () => {
    const board = pickBoard(facts());
    expect(board.lead).toMatchObject({
      id: "connect",
      block: "setup",
      eyebrow: { done: 0, total: 4 },
      cta: { kind: "action", action: "connect_account" },
    });
    // Its round Hide writes the checklist's key: the step and the checklist go together.
    expect(board.lead?.dismissKey).toBe("setup");
    // A needed step leading has no Skip.
    expect(board.lead?.skip).toBeUndefined();
    expect(board.panel).toMatchObject({ kind: "checklist", done: 0, total: 4, dismissKey: "setup" });
    expect(rows(board)).toEqual(["connect", "post", "ai", "voice"]);
    // The lead holds the one connect button; its row is that button again (the list draws it for the mouse
    // only, no view of its own); the style (no account yet) has none.
    const connectRow = board.panel!.rows[0];
    expect(connectRow).toMatchObject({
      cta: { kind: "action", action: "connect_account" },
      view: false,
      step: { next: true, n: 1 },
    });
    // Every step is numbered; the optional ones may be skipped; the style waits for an account (no button).
    expect(board.panel!.rows.map((r) => [r.step?.n, r.step?.skippable])).toEqual([
      [1, false],
      [2, false],
      [3, true],
      [4, true],
    ]);
    const voice = board.panel!.rows.find((r) => r.id === "voice")!;
    expect(voice.step).toMatchObject({ blocked: true });
    expect(voice.cta).toBeNull();
    expect(voice.sub.id).toBe("start.band.setup.voice.blocked_line");
    // No account: no try item is theirs yet, and no filler tile stands in.
    expect(tiles(board)).toEqual([]);
  });

  it("a Google signup's connect step speaks of the two-tap networks, unless its old hero was hidden", () => {
    expect(pickBoard(facts({ setup: { signup_method: "google" } })).lead?.title.id).toBe("start.band.google.title");
    const hid = pickBoard(facts({ setup: { signup_method: "google" }, hidden: hidden(["connect_google", NOW]) }));
    expect(hid.lead?.title.id).toBe("start.band.setup.connect.label");
  });

  it("setup open, an account, no post: the post step seeds the composer; untried try items as tiles", () => {
    const board = pickBoard(facts({ setup: ACCOUNT }));
    expect(board.lead).toMatchObject({ id: "post", eyebrow: { done: 1, total: 4 } });
    expect(board.lead?.cta).toMatchObject({ kind: "prompt", prompt: { id: "start.band.setup.post.prompt" } });
    expect(board.panel).toMatchObject({ kind: "checklist", done: 1 });
    // Nothing in the catalogue is theirs before the first post; what the agent makes is Try Postory's, under the board.
    expect(tiles(board)).toEqual([]);
    expect(creates(board)).toEqual(ALL_CREATES);
    // A try item goes to the tiles, in the catalogue's order; one showing the post step's own picture waits for another board.
    expect(tiles(pickBoard(facts({ setup: ACCOUNT }), WITH_TRIES))).toEqual(["try-one", "try-two"]);
    const same = [tryItem("try-one", { media: "create" }), TRY_ITEMS[1], ...CATALOG];
    expect(tiles(pickBoard(facts({ setup: ACCOUNT }), same))).toEqual(["try-two"]);
  });

  it("setup open, a first post, no AI app: the AI step leads; try items, then a second network", () => {
    const board = pickBoard(facts({ setup: POSTED }));
    expect(board.lead).toMatchObject({ id: "ai", eyebrow: { done: 2, total: 4 }, cta: { kind: "link" }, skip: "ai" });
    expect(tiles(board)).toEqual(["add-network"]);
    expect(tiles(pickBoard(facts({ setup: POSTED }), WITH_TRIES))).toEqual(["try-one", "try-two"]);
    const tried = pickBoard(facts({ setup: { ...POSTED, ...TRIED } }), WITH_TRIES);
    expect(tiles(tried)).toEqual(["add-network"]);
    // The AI app is the lead's own step: never a tile beside it.
    expect(everywhere(tried)).not.toContain("ai-connect");
  });

  it("a skipped step: struck with no button, the next optional step leads; all resolved, setup closes", () => {
    const board = pickBoard(facts({ setup: { ...POSTED, voice_connection_id: "c1" }, skipped: new Set(["ai"]) }));
    expect(board.lead).toMatchObject({ id: "voice", eyebrow: { done: 2, total: 3 }, skip: "voice" });
    const ai = board.panel!.rows.find((r) => r.id === "ai")!;
    expect(ai).toMatchObject({ cta: null, step: { skipped: true, skippable: false } });
    // The style, with an account, opens that account's page.
    expect(board.lead?.cta).toMatchObject({ kind: "link", href: "/accounts/c1", label: { id: "start.band.setup.voice.cta" } });
    // An account it cannot read (LinkedIn alone): it asks for one it can.
    const linkedin = pickBoard(facts({ setup: { ...POSTED, connected_platforms: ["linkedin"] }, skipped: new Set(["ai"]) }));
    expect(linkedin.lead?.cta).toMatchObject({ kind: "action", label: { id: "start.band.setup.voice.connect" } });
    // Both skipped: setup is finished, the board is the closed one even before the flag lands.
    const closed = pickBoard(facts({ setup: POSTED, skipped: new Set(["ai", "voice"]) }));
    expect(closed.panel?.kind).not.toBe("checklist");
    expect(closed.lead?.block).not.toBe("setup");
  });

  it("setup done: the newest launch leads; Ask the agent is the tasks; the tiles skip both", () => {
    // The real catalogue on two networks, the AI app connected: nothing of the board is left, one task no panel.
    const real = pickBoard(facts({ setup: DONE, setupDone: true }));
    expect([real.lead, real.panel, real.tiles]).toEqual([null, null, []]);
    expect(creates(real)).toEqual(openFor(DONE));

    const board = pickBoard(facts({ setup: DONE, setupDone: true }), [LAUNCH_ITEM, ...WITH_TRIES], TWO_TASKS);
    expect(board.lead).toMatchObject({ id: "launch", block: "new", eyebrow: "pill", dismissKey: "new_launch" });
    expect(board.panel?.kind).toBe("prompts");
    // Past the first post, the cells are the agent's tasks; a try item is a tile.
    expect(rows(board)).toEqual(["task-a6", "task-a1"]);
    // A prompt row's sub is its prompt.
    expect(board.panel!.rows[1].sub.id).toBe("start.gallery.a1.prompt");
    expect(tiles(board)).toEqual(["try-one", "try-two"]);
    // The studio's formats are Try Postory's alone.
    expect(creates(board)).toEqual(openFor(DONE));
    // A format the user has made goes from the open ones.
    const madeSetup = { ...DONE, studio_video_made: true, studio_image_made: true };
    const made = pickBoard(facts({ setup: madeSetup, setupDone: true }));
    expect(creates(made)).toEqual(openFor(DONE).filter((id) => id !== "video" && id !== "image"));
    expect(openFor(madeSetup)).toEqual(creates(made));
  });

  it("writes once for every channel only for who has two or more, in words that fit anyone, the topic selected", () => {
    const two = pickBoard(facts({ setup: DONE, setupDone: true }), CATALOG, TWO_TASKS);
    const a6 = two.panel!.rows.find((r) => r.id === "task-a6")!;
    // It names the user's own networks: the agent writes one version for each network a message names.
    expect(a6.sub).toMatchObject({
      id: "start.band.task.a6.prompt",
      defaultMessage: "Write a post for {networks} about my news",
      values: { networks: ["X", "Threads"] },
    });
    expect(a6.cta).toMatchObject({
      kind: "prompt",
      prompt: { id: "start.band.task.a6.prompt", values: { networks: ["X", "Threads"] } },
      select: { id: "start.band.task.a6.topic" },
    });
    const three = pickBoard(
      facts({ setup: { ...DONE, connected_platforms: ["x", "bluesky", "threads"] }, setupDone: true }),
      CATALOG,
      TWO_TASKS,
    );
    expect(three.panel!.rows.find((r) => r.id === "task-a6")!.sub.values).toEqual({ networks: ["X", "Bluesky", "Threads"] });
    // One network: no cell for it.
    const task = PANEL_TASKS.find((t) => t.id === "a6")!;
    expect(task.when!(facts({ setup: POSTED }))).toBe(false);
    expect(task.when!(facts({ setup: DONE }))).toBe(true);
    // No task moves a post the user may not have.
    expect(PANEL_TASKS.map((t) => t.id)).not.toContain("a2");
  });

  it("past the launch window, a first post and no AI app: the AI app leads, a second network in the tiles", () => {
    const board = pickBoard(facts({ now: LATER, setup: POSTED, hidden: hidden(["setup", LATER]) }));
    expect(board.lead).toMatchObject({ id: "ai-connect", block: "ai-connect", dismissKey: "ai_connect" });
    // One network: no "Write once for every network", so no panel.
    expect(board.panel).toBeNull();
    expect(tiles(board)).toEqual(["add-network"]);
  });

  it("no AI-app lead: the first untried try item leads", () => {
    const board = pickBoard(facts({ now: LATER, setup: DONE, setupDone: true }), WITH_TRIES, TWO_TASKS);
    expect(board.lead?.id).toBe("try-one");
    expect(board.lead?.eyebrow).toBe("try");
    expect(rows(board)).toEqual(["task-a6", "task-a1"]);
    // Tried: none leads.
    expect(pickBoard(facts({ now: LATER, setup: { ...DONE, ...TRIED }, setupDone: true }), WITH_TRIES).lead).toBeNull();
  });

  it("gives every message for the agent its art; a move on its task's network", () => {
    const boards = [
      pickBoard(facts({ hidden: hidden(["setup", NOW]), setup: ACCOUNT }), WITH_TRIES),
      pickBoard(facts({ now: LATER, setup: DONE, setupDone: true }), CATALOG, TWO_TASKS),
    ];
    for (const board of boards) {
      expect(board.panel!.rows.every((r) => r.art), String(rows(board))).toBe(true);
    }
    expect(boards[0].panel!.rows.find((r) => r.id === "post")?.art).toEqual({
      photo: "/images/app/showcase/sketchbook.webp",
      badge: "post",
    });
    const tasks = Object.fromEntries(boards[1].panel!.rows.filter((r) => r.id.startsWith("task-")).map((r) => [r.id, r.art]));
    expect(tasks).toEqual({
      "task-a6": { result: "versions", platform: "x" },
      "task-a1": { result: "plan", platform: "x" },
    });
  });

  it("a launch pinned to advertise it leads everyone past setup until its day, with its own loop", () => {
    const launch: BoardItem = {
      id: "launch",
      kind: "new",
      block: "new",
      addedAt: new Date(LATER - 40 * DAY).toISOString().slice(0, 10),
      pinUntil: new Date(LATER + DAY).toISOString().slice(0, 10),
      title: { id: "t", defaultMessage: "t" },
      line: { id: "l", defaultMessage: "l" },
      media: "claude",
      cta: { kind: "link", href: "/x", label: { id: "c", defaultMessage: "c" } },
      dismissKey: "new_launch",
    };
    const catalog = [...CATALOG, launch];
    const past = facts({ now: LATER, setup: POSTED, setupDone: true });
    expect(pickBoard(past, catalog).lead).toMatchObject({ id: "launch", media: "claude" });
    expect(pickBoard({ ...past, now: LATER + 2 * DAY }, catalog).lead?.id).not.toBe("launch");
    // Setup open: its next step still leads, the launch goes to the tiles.
    expect(pickBoard(facts({ now: LATER, setup: POSTED }), catalog).lead?.id).toBe("ai");
  });
});

describe("the board's rules across the rows", () => {
  it("gives up to two tiles beside a panel and up to four without one; the studio's formats never among them", () => {
    const setup = { ...POSTED, connected_platforms: ["x", "threads"] };
    // Five tiles' worth, none leading.
    const many = ["t1", "t2", "t3", "t4", "t5"].map((id) => tryItem(id, { lead: false }));
    const catalog = [...many, ...CATALOG];
    const withPanel = pickBoard(facts({ now: LATER, setup, setupDone: true }), catalog, TWO_TASKS);
    expect(withPanel.panel).not.toBeNull();
    expect(tiles(withPanel)).toEqual(["t1", "t2"]);
    const noPanel = pickBoard(facts({ now: LATER, setup, setupDone: true, hidden: hidden(["prompts", LATER]) }), catalog, TWO_TASKS);
    expect(noPanel.panel).toBeNull();
    expect(tiles(noPanel)).toEqual(["t1", "t2", "t3", "t4"]);
    expect(creates(noPanel)).toEqual(openFor(setup));
    expect(tiles(noPanel).some((id) => ALL_CREATES.includes(id as (typeof ALL_CREATES)[number]))).toBe(false);
  });

  it("asks a user past setup with no post yet for one, and offers no task on posts they lack", () => {
    const setupHidden = hidden(["setup", NOW]);
    // The real catalogue: the first post alone is no choice, and nothing else is theirs yet.
    const real = pickBoard(facts({ setup: ACCOUNT, hidden: setupHidden }));
    expect([real.lead, real.panel]).toEqual([null, null]);
    const account = pickBoard(facts({ setup: ACCOUNT, hidden: setupHidden }), WITH_TRIES);
    expect(account.lead?.id).toBe("try-one");
    expect(rows(account)).toEqual(["post", "try-two"]);
    expect(account.panel!.rows[0]).toMatchObject({
      block: "setup",
      title: { id: "start.band.setup.post.label" },
      sub: { id: "start.band.setup.post.said" },
      cta: { kind: "prompt", prompt: { id: "start.band.setup.post.prompt" } },
      view: true,
    });

    // One card is no choice: no "Ask the agent" at all; nothing else on the board is theirs, only the Create row.
    const bare = pickBoard(facts({ hidden: setupHidden }));
    expect(bare.panel).toBeNull();
    expect(bare.lead).toBeNull();
    expect(creates(bare)).toEqual(ALL_CREATES);
    // Each card closes alone (its own key); every one closed, nothing is left.
    const cardKeys = TRY_STEPS.map((s) => [s.dismissKey, NOW] as [string, number]);
    expect(cardKeys).toHaveLength(ALL_CREATES.length);
    expect(creates(pickBoard(facts({ hidden: hidden(["setup", NOW], cardKeys[0]) })))).toEqual(ALL_CREATES.slice(1));
    expect(boardEmpty(pickBoard(facts({ hidden: hidden(["setup", NOW], ...cardKeys) })))).toBe(true);

    const posted = pickBoard(facts({ setup: DONE, hidden: setupHidden }), WITH_TRIES, TWO_TASKS);
    expect(rows(posted)).not.toContain("post");
    expect(rows(posted)).toContain("task-a6");
  });

  it("makes no Ask the agent of fewer than two cards: four tiles take the board instead", () => {
    // Everything tried: one task is left, so no panel.
    const tried = { now: LATER, setup: { ...DONE, ...TRIED }, setupDone: true };
    expect(pickBoard(facts(tried)).panel).toBeNull();
    // An account, no post, every try item hidden: only "Your first post" is left.
    const allTries = TRY_ITEMS.map((i): [string, number | null] => [i.dismissKey!, null]);
    const one = pickBoard(facts({ setup: ACCOUNT, hidden: hidden(["setup", NOW], ...allTries) }), WITH_TRIES);
    expect(one.panel).toBeNull();
    expect(one.tiles.length).toBeLessThanOrEqual(4);
    expect(everywhere(one)).not.toContain("post");
  });

  it("keeps every hide written before: try_ and new_ keys alike, one key written now", () => {
    const base = { now: LATER, setup: DONE, setupDone: true };
    const gone = (key: string, id: string) =>
      expect(everywhere(pickBoard(facts({ ...base, hidden: hidden([key, null]) })))).not.toContain(id);
    // A Try Postory step keeps the key of the board tile it replaced: who closed "Plan your week" there closed it.
    expect(TRY_STEPS.find((s) => s.id === "plan")?.dismissKey).toBe("try_plan");
    gone("try_plan", "plan");
    gone("try_image", "image");
    // An item's legacy key hides it as its own key does.
    const renamed = [tryItem("try-one", { dismissKey: "try_one_now", legacyKeys: ["new_one"] })];
    for (const key of ["try_one_now", "new_one"]) {
      expect(everywhere(pickBoard(facts({ ...base, hidden: hidden([key, null]) }), renamed))).not.toContain("try-one");
    }
    expect(everywhere(pickBoard(facts(base), renamed))).toContain("try-one");
    // Every catalogue entry can be hidden, each under a key of its own.
    const keys = CATALOG.map((i) => i.dismissKey);
    expect(keys.every(Boolean)).toBe(true);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it("never lapses a hide: setup, a second network and Ask the agent stay hidden, dated long ago or undated", () => {
    const posted = { setup: POSTED, setupDone: true };
    const tried = { setup: { ...DONE, ...TRIED }, setupDone: true };
    // Unhidden, each shows.
    expect(everywhere(pickBoard(facts(posted)))).toContain("add-network");
    expect(pickBoard(facts(tried), CATALOG, TWO_TASKS).panel?.kind).toBe("prompts");
    for (const at of [NOW - 15 * DAY, NOW - 400 * DAY, null]) {
      const setup = pickBoard(facts({ setup: ACCOUNT, hidden: hidden(["setup", at]) }));
      expect(setup.lead?.block).not.toBe("setup");
      expect(setup.panel?.kind).not.toBe("checklist");
      expect(everywhere(pickBoard(facts({ ...posted, hidden: hidden(["add_network", at]) })))).not.toContain("add-network");
      expect(pickBoard(facts({ ...tried, hidden: hidden(["prompts", at]) }), CATALOG, TWO_TASKS).panel).toBeNull();
    }
  });

  it("brings Ask the agent back only for a task added after its hide", () => {
    const added = "2026-12-01";
    const tasks = [...PANEL_TASKS, { ...PANEL_TASKS[0], id: "a1", addedAt: added }];
    const base = { now: Date.parse(added) + 5 * DAY, setup: { ...DONE, ...TRIED }, setupDone: true };
    const pick = (at: number | null) => pickBoard(facts({ ...base, hidden: hidden(["prompts", at]) }), CATALOG, tasks);
    // Hidden before the new task: the panel is back, the new task in it.
    expect(rows(pick(Date.parse(added) - DAY))).toContain("task-a1");
    // An undated hide is older than any task.
    expect(pick(null).panel?.kind).toBe("prompts");
    // Hidden after it: it stays hidden.
    expect(pick(Date.parse(added) + DAY).panel).toBeNull();
    // With no dated task, a hide holds.
    expect(pickBoard(facts({ ...base, hidden: hidden(["prompts", null]) }), CATALOG, TWO_TASKS).panel).toBeNull();
  });

  it("lapses the AI app 30 days after it first showed", () => {
    const base = { now: LATER, setup: POSTED, setupDone: true };
    expect(pickBoard(facts({ ...base, seen: new Map([["ai_connect", LATER - 29 * DAY]]) })).lead?.id).toBe("ai-connect");
    expect(everywhere(pickBoard(facts({ ...base, seen: new Map([["ai_connect", LATER - 31 * DAY]]) })))).not.toContain(
      "ai-connect",
    );
  });

  it("never shows a thing twice, whatever the user hid; everything hidden, nothing at all", () => {
    const catalog = [LAUNCH_ITEM, ...WITH_TRIES];
    const everyKey = hidden(
      ...catalog.flatMap((i) => [i.dismissKey, ...(i.legacyKeys ?? [])]).filter((k): k is string => !!k).map(
        (k) => [k, null] as [string, null],
      ),
      ...TRY_STEPS.map((s) => [s.dismissKey, null] as [string, null]),
      ["setup", null],
      ["prompts", null],
    );
    const cases: BandFacts[] = [
      facts({ verified: false, setup: null }),
      facts({ setup: null }),
      facts(),
      facts({ setup: ACCOUNT }),
      facts({ setup: POSTED }),
      facts({ setup: { ...DONE, ...TRIED }, setupDone: true }),
      facts({ setup: { ...DONE, ...TRIED }, setupDone: true, hidden: everyKey }),
      facts({ setup: DONE, setupDone: true, hidden: everyKey }),
    ];
    // The real catalogue, and the test's own (a launch, try items, two tasks).
    const pick = [(f: BandFacts) => pickBoard(f), (f: BandFacts) => pickBoard(f, catalog, TWO_TASKS)];
    for (const board of pick.flatMap((p) => cases.map(p))) {
      // The next step's checklist row is the lead itself (no view of its own); nothing else repeats.
      const shown = [
        board.lead?.id,
        ...(board.panel?.rows.filter((r) => r.view).map((r) => r.id) ?? []),
        ...tiles(board),
        ...creates(board),
      ];
      expect(new Set(shown).size).toBe(shown.length);
    }
    // All hidden: no lead, no panel, no tile — the board is empty.
    for (const bare of pick.flatMap((p) => [p(cases[6]), p(cases[7])])) {
      expect({ ...bare, tries: bare.tries.open }).toEqual({ strips: [], lead: null, panel: null, tiles: [], tries: [] });
      expect(boardEmpty(bare)).toBe(true);
    }
    // Every lead past setup carries its Hide; only "Confirm your email" has none.
    for (const p of pick) {
      for (const f of cases.slice(1)) {
        const lead = p(f).lead;
        if (lead) expect(lead.dismissKey, lead.id).toBeTruthy();
      }
    }
  });

  it("never shows a tile with the lead's own picture (the connect step and a second network share one)", () => {
    const connect = pickBoard(facts());
    expect(connect.lead).toMatchObject({ id: "connect", media: "bento-calendar" });
    const cases: BandFacts[] = [
      facts({ verified: false, setup: null }),
      facts(),
      facts({ setup: ACCOUNT }),
      facts({ setup: POSTED }),
      facts({ setup: DONE, setupDone: true }),
      facts({ now: LATER, setup: { ...DONE, ...TRIED }, setupDone: true, hidden: hidden(["prompts", null]) }),
    ];
    // An item with the connect step's picture, for anyone: it waits for another board.
    const twin = tryItem("twin", { lead: false, media: "bento-calendar", when: undefined, done: undefined });
    for (const f of cases) {
      for (const board of [pickBoard(f), pickBoard(f, [twin, ...WITH_TRIES])]) {
        expect(board.tiles.every((t) => t.media !== board.lead?.media), `${board.lead?.id}: ${tiles(board)}`).toBe(true);
      }
    }
    expect(tiles(pickBoard(facts(), [twin, ...WITH_TRIES]))).not.toContain("twin");
  });

  it("gives the checklist rows their own short line; the lead keeps the long one", () => {
    const board = pickBoard(facts({ setup: ACCOUNT }));
    expect(board.panel!.rows.map((r) => r.sub.id)).toEqual([
      "start.band.setup.connect.short",
      "start.band.setup.post.short",
      "start.band.setup.ai.short",
      "start.band.setup.voice.short",
    ]);
    expect(pickBoard(facts()).panel!.rows.at(-1)?.sub.id).toBe("start.band.setup.voice.blocked_line");
    expect(board.lead?.line.id).toBe("start.band.setup.post.line");
    const preview = pickBoard(facts({ verified: false, setup: null }));
    expect(preview.panel!.rows.every((r) => String(r.sub.id).endsWith(".short"))).toBe(true);
  });

  it("gives a small tile its short line where it has one", () => {
    // A launch leads: the AI app is a tile beside a second network.
    const board = pickBoard(facts({ setup: POSTED, setupDone: true }), [LAUNCH_ITEM, ...CATALOG]);
    expect(board.lead?.id).toBe("launch");
    expect(board.tiles.find((t) => t.id === "ai-connect")!.line.id).toBe("start.band.ai.tile");
    // Without one, its line (written to fit).
    expect(board.tiles.find((t) => t.id === "add-network")!.line.id).toBe("start.band.add_network.line");
    expect(pickBoard(facts({ setup: POSTED })).lead?.line.id).toBe("start.band.setup.ai.line");
  });

  it("finds the AI app in any form it shows", () => {
    const asLead = pickBoard(facts({ now: LATER, setup: POSTED, setupDone: true }));
    expect(asLead.lead?.id).toBe("ai-connect");
    expect(boardShows(asLead, "ai-connect")).toBe(true);
    // A launch leading, one network (no panel): the AI app is a tile beside the second network; the short video is
    // Try Postory's.
    const withLaunch = pickBoard(facts({ setup: { ...POSTED, studio_image_made: true }, setupDone: true }), [LAUNCH_ITEM, ...CATALOG]);
    expect(withLaunch.lead?.id).toBe("launch");
    expect(tiles(withLaunch)).toEqual(["add-network", "ai-connect"]);
    expect(boardShows(withLaunch, "video")).toBe(true);
    expect(boardShows(withLaunch, "ai-connect")).toBe(true);
  });

  it("puts a waiting approval on top as a strip, linked to it, until it expires", () => {
    const one = [{ proposal_id: "p1", expires_at: new Date(NOW + 60_000).toISOString() }];
    const board = pickBoard(facts({ approvals: one, setupDone: true }));
    expect(board.strips.map((s) => s.id)).toEqual(["mcp-approval"]);
    const cta = board.strips[0].cta;
    expect(cta.kind === "link" && cta.href).toBe("/ai-apps/approve?proposal=p1");
    const gone = [{ proposal_id: "p1", expires_at: new Date(NOW - 1).toISOString() }];
    expect(pickBoard(facts({ approvals: gone, setupDone: true })).strips).toEqual([]);
  });
});

describe("the band's flags and helpers", () => {
  it("reads hidden keys with when, and old undated hides as for good", () => {
    const keys = hiddenKeys({ start_hidden_setup: true, start_hidden_ask_ai: ago(3), start_hidden_x: false, popover_shown: true });
    expect([...keys.keys()]).toEqual(["setup", "ask_ai"]);
    expect(keys.get("setup")).toBeNull();
    expect(isHidden({ hidden: keys }, "setup")).toBe(true);
    expect(seenKeys({ start_seen_ai_connect: ago(2), start_seen_bad: "soon" })).toEqual(new Map([["ai_connect", NOW - 2 * DAY]]));
  });

  it("selects the link in a seeded prompt for the user's own", () => {
    const text = "Turn my YouTube video into a 5-post thread: youtube.com/watch?v=…";
    const [from, to] = linkRange(text)!;
    expect(text.slice(from, to)).toBe("youtube.com/watch?v=…");
    expect(linkRange("Plan 5 posts for next week")).toBeNull();
  });

  it("selects a prompt's placeholder phrase for the user's own topic", () => {
    const text = "Plan 5 posts for next week about my product at my best times";
    const [from, to] = partRange(text, "my product")!;
    expect(text.slice(from, to)).toBe("my product");
    expect(partRange(text, "my shop")).toBeNull();
    expect(partRange(text, "")).toBeNull();
  });

  it("joins a message's list value in the reader's language", () => {
    const intl = { formatList: (list: readonly string[]) => new Intl.ListFormat("en", { type: "conjunction" }).format(list) };
    const line = { id: "x", defaultMessage: "{networks}", values: { networks: ["X", "Threads", "Bluesky"], one: "a" } };
    expect(bandValues(intl, line)).toEqual({ networks: "X, Threads, and Bluesky", one: "a" });
    expect(bandValues(intl, { id: "y", defaultMessage: "y" })).toBeUndefined();
  });

  it("names in the connect step only the networks this server offers, every one until its catalog loads", () => {
    const intl = { formatList: (list: readonly string[]) => list.join("|") };
    const line = STEP_TEXT.connect.line;
    expect(offeredNetworks(null).map((n) => n.key)).toHaveLength(12);
    setNetworksCatalog(networksCatalogWithout("instagram", "facebook", "tiktok", "youtube", "pinterest", "mastodon", "telegram", "discord", "linkedin"));
    expect(offeredNetworks().map((n) => n.key)).toEqual(["x", "threads", "bluesky"]);
    expect(bandValues(intl, line)).toEqual({ networks: "X|Threads|Bluesky" });
  });

  it("orders launches newest first, same-day ones in list order, the undated last", () => {
    const e = (id: string, addedAt?: string) => ({ id, addedAt });
    expect(
      orderEntries([e("old", "2026-10-01"), e("none"), e("a", "2026-11-01"), e("new", "2026-12-01"), e("b", "2026-11-01")]).map(
        (x) => x.id,
      ),
    ).toEqual(["new", "a", "b", "old", "none"]);
  });

  it("shows a stand-in still for a loop not delivered yet, and the loop once it lands", () => {
    expect(bandMedia(() => ({}))["link-thread"]).toEqual({ poster: "/images/app/showcase/weeknight-pasta.webp" });
    const landed = { poster: "/videos/home/link-thread.webp?v=1", mp4: "/videos/home/link-thread.mp4?v=1" };
    expect(bandMedia((n) => (n === "link-thread" ? landed : {}))["link-thread"]).toEqual(landed);
  });
});
