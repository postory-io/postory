import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { controllableIntersectionObserver } from "@/test/fakes/browser";
import { makeLapsedUser, makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { setLimitErrorHandler } from "@/services/api";

import { BAND_LOOPS, type BandMedia } from "./bandMedia";
import { examplesFor, triedFlag, TRY_CHAPTERS, TRY_STEPS, type TryChapterId } from "./trySteps";
import { CATALOG } from "./catalog";
import type { HomeSetup } from "./setupSteps";
import { StartBand } from "./StartBand";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const { capture } = vi.hoisted(() => ({ capture: vi.fn() }));
vi.mock("@/lib/analytics", () => ({ default: { capture } }));

const MEDIA = Object.fromEntries(
  BAND_LOOPS.map((n) => [n, { poster: `/videos/home/${n}.webp?v=abc` }]),
) as BandMedia;

const SETUP = "/api/home/setup";
/** Long after any launch: nothing wears "New", so the lead is the rule's evergreen pick. */
const QUIET = Date.parse("2026-11-18") + 60 * 86_400_000;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(QUIET);
  capture.mockClear();
});
afterEach(() => vi.useRealTimers());

/** A new account's setup read: nothing done. */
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

function reads(
  setup: Partial<HomeSetup> = {},
  { approvals = [] }: { approvals?: unknown[] } = {},
) {
  return [
    http.get(api(SETUP), () => HttpResponse.json({ ...NOTHING, ...setup })),
    http.get(api("/api/mcp/approvals"), () => HttpResponse.json({ items: approvals })),
    // A finished setup is recorded once (useStartBand); answered here so every finished-setup test is quiet.
    http.patch(api("/api/auth/onboarding/flag/start_setup_done"), () => HttpResponse.json({ message: "OK" })),
    // The AI app dates its first showing (it lapses 30 days after).
    http.patch(api("/api/auth/onboarding/flag/start_seen_ai_connect"), () => HttpResponse.json({ message: "OK" })),
  ];
}

/** Setup done on two networks, an AI app connected, a writing style ready. */
const SET_UP: Partial<HomeSetup> = {
  account_connected: true,
  connected_platforms: ["x", "threads"],
  first_post: true,
  ai_connected: true,
  voice_ready: true,
};
const SETUP_HIDDEN = { onboarding_checklist: { start_hidden_setup: true } };
/** The "Try Postory" steps a setup read already counts as done (made before: a first post is a scheduled one). */
const madeSteps = (setup: Partial<HomeSetup>) => TRY_STEPS.filter((s) => s.made?.({ ...NOTHING, ...setup })).map((s) => s.id);
/** A chapter's steps, in order. */
const chapterIds = (chapter: TryChapterId) => TRY_STEPS.filter((s) => s.chapter === chapter).map((s) => s.id);

/** The "Try Postory" seed of the last render. */
let tryStep = vi.fn();
function renderBand(user = makeUser(), onTry = vi.fn(), strict = false, onReady = vi.fn()) {
  tryStep = vi.fn();
  renderWith(<StartBand media={MEDIA} onTry={onTry} onTryStep={tryStep} onReady={onReady} />, { auth: { user }, reactStrictMode: strict });
  return onTry;
}
/** What "Try Postory" shows of every step open: the mixed row, with the three leading examples first. */
const FIRST_TRIES = examplesFor([...TRY_STEPS], "all").map((s) => s.id);

const tileIds = () => screen.queryAllByTestId("start-tile").map((t) => t.getAttribute("data-id"));
const createIds = () => screen.queryAllByTestId("start-try-card").map((c) => c.getAttribute("data-id"));
const rowIds = () => screen.queryAllByTestId("start-panel-row").map((r) => r.getAttribute("data-id"));
const tryCard = (id: string) => screen.getAllByTestId("start-try-card").find((c) => c.getAttribute("data-id") === id)!;
const chapterTab = (id: TryChapterId) => screen.getAllByTestId("start-try-chapter").find((c) => c.getAttribute("data-id") === id)!;

describe("while setup is open", () => {
  it("offers a single setup action for the selected channel and the shared channel picker", async () => {
    server.use(...reads());
    renderBand();
    const card = await screen.findByTestId("start-lead");
    expect(card).toHaveAttribute("data-id", "connect");
    expect(card).toHaveAttribute("data-view-form", "lead");
    expect(screen.queryByTestId("start-panel")).toBeNull();
    expect(within(card).getByRole("heading")).toHaveTextContent("Where do you want to post?");
    expect(within(card).getAllByRole("button", { name: "Hide" })).toHaveLength(1);
    expect(tileIds()).toEqual([]);
    for (const name of ["LinkedIn", "X", "Facebook", "YouTube", "Threads", "Instagram"]) {
      fireEvent.click(within(card).getByRole("button", { name }));
      expect(within(card).getByRole("button", { name: `Connect ${name}` })).toBeInTheDocument();
      expect(within(card).queryByRole("link")).toBeNull();
    }
    // The picker opens over Home: never a link to Settings, never one network's sign-in.
    fireEvent.click(within(card).getByRole("button", { name: "Connect Instagram" }));
    const picker = await screen.findByTestId("add-account-menu");
    for (const tile of ["instagram", "instagram_standalone"]) {
      expect(within(picker).getByTestId(`add-account-${tile}`)).toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(within(card).getByRole("button", { name: "More" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });


  it.each([ ["api", "/docs/api/quickstart"]] as const)(
    "offers a test after key creation for %s and moves on only when connected",
    async (client, guide) => {
      server.use(...reads({ setup_client: client, key_pending: true }));
      renderBand();
      const card = await screen.findByTestId("start-lead");
      expect(within(card).getByText(client === "api" ? "See how to test" : "Set up the node")).toHaveAttribute("href", guide);
      server.use(...reads({ setup_client: client, ai_connected: true }));
      fireEvent.focus(window);
      await waitFor(() => expect(screen.getByTestId("start-lead")).toHaveAttribute("data-id", "connect"));
    },
  );

  it("reads setup once", async () => {
    server.use(...reads());
    const requests = captureRequests();
    renderBand(makeUser(), vi.fn(), true);

    await screen.findByTestId("start-lead");
    expect(await requests.matching(new RegExp(SETUP))).toHaveLength(1);
  });

  it("seeds the first post from the lead, never sending, and ticks the connected step", async () => {
    const conn = "11111111-1111-1111-1111-111111111111";
    server.use(...reads({ account_connected: true, connected_platforms: ["x"], voice_connection_id: conn }));
    const onTry = renderBand();

    const lead = await screen.findByTestId("start-lead");
    expect(lead).toHaveAttribute("data-id", "post");
    expect(screen.queryByTestId("start-panel")).toBeNull();
    // No first post: nothing in the catalogue is theirs yet; what the agent makes is Try Postory's, under the board.
    expect(tileIds()).toEqual([]);
    expect(createIds()).toEqual(FIRST_TRIES);

    fireEvent.click(within(lead).getByRole("button", { name: /Write it/ }));
    expect(onTry).toHaveBeenCalledWith({ block: "setup", entry: "post", prompt: "Write a post about ", select: null });
    expect(capture).toHaveBeenCalledWith("start_band_clicked", { block: "setup", entry_id: "post", cta: "prompt", form: "lead" });

    expect(within(lead).getAllByTestId("start-board-cta")).toHaveLength(1);
  });

  it("hides the entire card under the existing setup key and keeps Try Postory", async () => {
    server.use(
      ...reads(),
      http.patch(api("/api/auth/onboarding/flag/start_hidden_setup"), () => HttpResponse.json({ message: "OK" })),
    );
    const requests = captureRequests();
    const onReady = vi.fn();
    renderBand(makeUser(), vi.fn(), false, onReady);

    const lead = await screen.findByTestId("start-lead");
    expect(lead).toHaveAttribute("data-id", "connect");
    fireEvent.click(within(lead).getByTestId("start-board-hide"));
    // No account: nothing on the board is theirs yet; making a photo or a video is.
    await waitFor(() => expect(screen.queryByTestId("start-board")).toBeNull());
    expect(createIds()).toEqual(FIRST_TRIES);
    expect(onReady).toHaveBeenCalled();
    await waitFor(async () =>
      expect(await requests.matching(/onboarding\/flag\/start_hidden_setup/)).toHaveLength(1),
    );
    expect(capture).toHaveBeenCalledWith("start_band_clicked", { block: "setup", entry_id: "connect", cta: "hide", form: "lead" });
  });

  it("skipping AI advances to the channel profile with Undo", async () => {
    const conn = "11111111-1111-4111-8111-111111111111";
    server.use(
      ...reads({ account_connected: true, connected_platforms: ["x"], first_post: true, voice_connection_id: conn }),
      http.patch(api("/api/auth/onboarding/connect_ai/skip"), async () => {
        await delay("infinite");
        return HttpResponse.json({});
      }),
    );
    const requests = captureRequests();
    renderBand();

    const lead = await screen.findByTestId("start-lead");
    expect(lead).toHaveAttribute("data-id", "ai");
    fireEvent.click(within(lead).getByRole("button", { name: "Skip" }));

    expect(await screen.findByTestId("start-setup-undo-ai")).toBeInTheDocument();
    expect(screen.getByTestId("start-lead")).toHaveAttribute("data-id", "voice");
    expect(within(screen.getByTestId("start-lead")).getByRole("link", { name: /Build your profile/ })).toHaveAttribute("href", `/accounts/${conn}`);
    await waitFor(async () => expect(await requests.matching(/onboarding\/connect_ai\/skip/)).toHaveLength(1));
    expect(capture).toHaveBeenCalledWith("start_band_clicked", { block: "setup", entry_id: "ai", cta: "skip", form: "lead" });
  });

  it("keeps setup open with the style left, three done", async () => {
    server.use(...reads({ ...SET_UP, voice_ready: false }));
    renderBand();
    const lead = await screen.findByTestId("start-lead");
    expect(lead).toHaveAttribute("data-id", "voice");
    expect(within(lead).getByRole("heading")).toHaveTextContent("Your channel profile");
  });

  it("records a finished setup so it never comes back, the style skipped", async () => {
    server.use(...reads({ ...SET_UP, voice_ready: false }));
    const requests = captureRequests();
    renderBand(makeUser({ onboarding_checklist: { writing_style: "skipped" } }));

    // The checklist is gone (nothing else of the board is theirs: the board goes with it); Try Postory stays.
    await waitFor(async () => expect(await requests.matching(/onboarding\/flag\/start_setup_done/)).toHaveLength(1));
    expect(await screen.findByTestId("start-try")).toBeInTheDocument();
    expect(screen.queryByTestId("start-board")).toBeNull();
  });

  it("records a finished setup so it never comes back, every step done", async () => {
    server.use(
      ...reads(SET_UP),
      http.patch(api("/api/auth/onboarding/flag/start_setup_done"), () => HttpResponse.json({ message: "OK" })),
    );
    const requests = captureRequests();
    renderBand();

    await waitFor(async () => expect(await requests.matching(/onboarding\/flag\/start_setup_done/)).toHaveLength(1));
    expect(await screen.findByTestId("start-try")).toBeInTheDocument();
    expect(screen.queryByTestId("start-board")).toBeNull();
  });
});

describe("past setup", () => {
  it("shows no board once nothing on it is theirs; Try Postory under it shows a mix and filters by topic", async () => {
    server.use(...reads(SET_UP));
    renderBand(makeUser(SETUP_HIDDEN));

    const tries = await screen.findByTestId("start-try");
    // The AI app connected, two networks, the one agent task no choice alone: no lead, no panel, no tile.
    expect(screen.queryByTestId("start-board")).toBeNull();
    expect(within(tries).getByRole("heading", { name: "Try what Postory can do" })).toBeInTheDocument();
    const made = madeSteps(SET_UP);
    expect(screen.getByTestId("start-try-progress")).toHaveTextContent(`${made.length} of ${TRY_STEPS.length} tried`);

    // All examples is selected until a filter is chosen.
    const tabs = screen.getAllByTestId("start-try-chapter");
    expect(tabs.map((t) => t.getAttribute("data-id"))).toEqual(["all", "automation", ...TRY_CHAPTERS.map((c) => c.id)]);
    expect(tabs.filter((t) => t.getAttribute("aria-pressed") === "true")).toEqual([tabs[0]]);

    // A step already made leaves its row (the Setup panel tries it again); the open ones stay.
    expect(made).toContain("schedule");
    expect(createIds()).toEqual(FIRST_TRIES.filter((id) => !made.includes(id)));


    // A filter opens its topic.
    const second = TRY_CHAPTERS[1];
    fireEvent.click(chapterTab(second.id));
    expect(chapterTab(second.id)).toHaveAttribute("aria-pressed", "true");
    expect(tabs[0]).toHaveAttribute("aria-pressed", "false");
    expect(createIds()).toEqual(chapterIds(second.id));
    expect(capture).toHaveBeenCalledWith("start_band_clicked", {
      block: "try-this",
      entry_id: `chapter-${second.id}`,
      cta: "link",
      form: "row",
    });
  });


  it("previews the same three photos the composer gets, without seeding on a slide change", async () => {
    server.use(...reads(SET_UP));
    renderBand(makeUser(SETUP_HIDDEN));
    await screen.findByTestId("start-try");
    const card = within(tryCard("carousel"));
    const carousel = card.getByTestId("gallery-carousel");
    fireEvent.keyDown(carousel, { key: "ArrowRight" });
    expect(card.getByTestId("gallery-carousel-counter")).toHaveTextContent("2/3");
    expect(tryStep).not.toHaveBeenCalled();
    fireEvent.click(card.getByTestId("start-try-go"));
    const [step] = tryStep.mock.calls[0];
    expect(step.refs).toHaveLength(3);
    expect(step.art.slides).toEqual(step.refs);
  });

  it("hides one tile for good, under its one key", async () => {
    // One network, a first post, the AI app connected: a second network is the one tile, no lead beside it.
    server.use(
      ...reads({ ...SET_UP, connected_platforms: ["x"] }),
      http.patch(api("/api/auth/onboarding/flag/start_hidden_add_network"), () => HttpResponse.json({ message: "OK" })),
    );
    const requests = captureRequests();
    renderBand(makeUser(SETUP_HIDDEN));

    await screen.findByTestId("start-board");
    expect(tileIds()).toEqual(["add-network"]);
    const tile = screen.getAllByTestId("start-tile").find((t) => t.getAttribute("data-id") === "add-network")!;
    fireEvent.click(within(tile).getByTestId("start-board-hide"));
    await waitFor(() => expect(tileIds()).toEqual([]));
    // The board is gone with it; Try Postory stays.
    expect(screen.queryByTestId("start-board")).toBeNull();
    expect(screen.getByTestId("start-try")).toBeInTheDocument();
    await waitFor(async () => expect(await requests.matching(/onboarding\/flag\/start_hidden_add_network/)).toHaveLength(1));
    expect(capture).toHaveBeenCalledWith("start_band_clicked", { block: "new", entry_id: "add-network", cta: "hide", form: "tile" });
  });

  it("makes the whole Try card its button, seeding its step; Skip takes it alone from its chapter's row", async () => {
    server.use(
      ...reads(SET_UP),
      http.patch(api("/api/auth/onboarding/flag/start_hidden_try_image"), () => HttpResponse.json({ message: "OK" })),
    );
    const requests = captureRequests();
    const onTry = renderBand(makeUser(SETUP_HIDDEN));

    await screen.findByTestId("start-try");
    const imageStep = TRY_STEPS.find((s) => s.id === "image")!;
    fireEvent.click(chapterTab(imageStep.chapter));
    const image = tryCard("image");
    fireEvent.click(within(image).getByRole("button", { name: `Try in chat ${imageStep.title.defaultMessage}` }));
    expect(tryStep).toHaveBeenCalledTimes(1);
    const [step, prompt, select] = tryStep.mock.calls[0];
    expect(step).toMatchObject({ id: "image", refs: [{ name: "lip-gloss.jpg" }] });
    expect(prompt).toMatch(/^Make a 4:5 Instagram photo with the lip gloss I attach/);
    expect(select).toBeNull();
    // Try seeds the step, never the board's own prompt path.
    expect(onTry).not.toHaveBeenCalled();
    expect(capture).toHaveBeenCalledWith("start_band_clicked", { block: "try-this", entry_id: "image", cta: "prompt", form: "row" });

    // Skip affects one card: the image goes, the rest of its chapter stays, the tab still on it.
    fireEvent.click(within(image).getByTestId("start-try-hide"));
    await waitFor(() => expect(createIds()).toEqual(chapterIds(imageStep.chapter).filter((id) => id !== "image")));
    expect(screen.getByTestId("start-try-progress")).toHaveTextContent(`1 of ${TRY_STEPS.length - 1} tried`);
    expect(chapterTab(imageStep.chapter)).toHaveAttribute("aria-pressed", "true");
    await waitFor(async () => expect(await requests.matching(/onboarding\/flag\/start_hidden_try_image/)).toHaveLength(1));
    expect(capture).toHaveBeenCalledWith("start_band_clicked", { block: "try-this", entry_id: "image", cta: "hide", form: "row" });
  });

  it("returns to the mixed row after the last open example in the selected topic is skipped", async () => {
    server.use(...reads(SET_UP), http.patch(api("/api/auth/onboarding/flag/start_hidden_try_image"), () => HttpResponse.json({ message: "OK" })));
    renderBand(makeUser({ onboarding_checklist: { start_hidden_setup: true, start_tried_thumbnail: true, start_tried_carousel: true } }));
    await screen.findByTestId("start-try");
    fireEvent.click(chapterTab("visuals"));
    expect(createIds()).toEqual(["image"]);
    fireEvent.click(within(tryCard("image")).getByTestId("start-try-hide"));
    await waitFor(() => expect(chapterTab("visuals")).toBeUndefined());
    expect(createIds()).toContain("youtube");
    expect(createIds()).not.toContain("image");
  });

  it("takes a step the user already made out of its row: a made video is gone, counted tried", async () => {
    const setup = { ...SET_UP, studio_video_made: true };
    server.use(...reads(setup));
    renderBand(makeUser(SETUP_HIDDEN));
    await screen.findByTestId("start-try");
    const made = madeSteps(setup);
    expect(made).toContain("video");
    expect(screen.getByTestId("start-try-progress")).toHaveTextContent(`${made.length} of ${TRY_STEPS.length} tried`);
    fireEvent.click(chapterTab("video"));
    expect(createIds()).not.toContain("video");
  });

  it("takes the section away once every step is resolved, and with nothing else theirs, the band", async () => {
    server.use(...reads(SET_UP));
    const onReady = vi.fn();
    const tried = Object.fromEntries(TRY_STEPS.map((s) => [triedFlag(s.id), "2026-12-08T10:00:00Z"]));
    renderBand(makeUser({ onboarding_checklist: { ...SETUP_HIDDEN.onboarding_checklist, ...tried } }), vi.fn(), false, onReady);

    await waitFor(() => expect(onReady).toHaveBeenCalled());
    expect(screen.queryByTestId("start-try")).toBeNull();
    expect(screen.queryByTestId("start-band")).toBeNull();
  });

  it("renders nothing once every block is hidden, and still lets what is under it mount", async () => {
    server.use(...reads(SET_UP));
    const onReady = vi.fn();
    const all = Object.fromEntries(
      ["setup", "prompts", ...CATALOG.map((i) => i.dismissKey!), ...TRY_STEPS.map((s) => s.dismissKey)].map((k) => [
        `start_hidden_${k}`,
        true,
      ]),
    );
    const { container } = renderWith(<StartBand media={MEDIA} onTry={vi.fn()} onReady={onReady} />, {
      auth: { user: makeUser({ onboarding_checklist: all }) },
    });

    await waitFor(() => expect(onReady).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("start-band")).toBeNull();
    expect(container.querySelector(".sb")).toBeNull();
  });
});

describe("the board's layout, by what is left", () => {
  // Past (hidden) setup or with it open, each layout the catalogue can make (the panel's: band.test.ts, on a catalogue
  // of its own): the AI app leads while it is theirs, a second network is the tile for who has one network.
  const ONE = { ...SET_UP, connected_platforms: ["x"] };
  it.each([
    ["a tile beside the setup card", { ...ONE, voice_ready: false }, {}, "true", "setup", "1"],
    ["the lead and one tile", { ...ONE, ai_connected: false }, { start_hidden_setup: true }, "true", "none", "1"],
    ["the lead alone", { ...SET_UP, ai_connected: false }, { start_hidden_setup: true }, "true", "none", "0"],
    ["a tile alone, no lead", ONE, { start_hidden_setup: true }, "none", "none", "1"],
  ])("lays out %s", async (_name, setup, checklist, lead, panel, count) => {
    server.use(...reads(setup));
    renderBand(makeUser({ onboarding_checklist: checklist }));

    const board = await screen.findByTestId("start-board");
    expect(board).toHaveAttribute("data-lead", lead);
    expect(board).toHaveAttribute("data-panel", panel);
    expect(board).toHaveAttribute("data-tiles", count);
    expect(screen.queryAllByTestId("start-tile")).toHaveLength(Number(count));
    expect(screen.queryAllByTestId("start-lead")).toHaveLength(lead === "true" ? 1 : 0);
  });
});

describe("in view mode (no trial, no plan)", () => {
  const plans = vi.fn();
  beforeEach(() => {
    plans.mockClear();
    setLimitErrorHandler(plans);
  });
  afterEach(() => setLimitErrorHandler(null));
  /** A press that opens the plans, once, and goes nowhere. */
  const asksForPlan = (el: HTMLElement) => {
    plans.mockClear();
    const stayed = !fireEvent.click(el);
    expect(plans, el.textContent ?? "").toHaveBeenCalledTimes(1);
    expect(plans).toHaveBeenCalledWith({ code: "subscription_required" });
    if (el.closest("a")) expect(stayed).toBe(true);
  };

  it("shows what a trial shows; looking around is free, each act and link opens the plans", async () => {
    server.use(...reads());
    const requests = captureRequests();
    renderBand(makeLapsedUser());
    const card = within(await screen.findByTestId("start-lead"));
    expect(card.getByRole("heading")).toHaveTextContent("Where do you want to post?");
    expect(createIds()).toEqual(FIRST_TRIES);
    expect(screen.getByTestId("start-try-progress")).toHaveTextContent(`0 of ${TRY_STEPS.length} tried`);

    asksForPlan(card.getByTestId("start-board-cta"));
    asksForPlan(card.getByRole("button", { name: "More" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    plans.mockClear();
    fireEvent.click(card.getByText("AI apps"));
    fireEvent.click(card.getByText("Codex"));
    expect(plans).not.toHaveBeenCalled();
    asksForPlan(card.getByTestId("start-board-cta"));
    asksForPlan(card.getByRole("link", { name: "More" }));
    fireEvent.click(card.getByText("Automations"));
    asksForPlan(card.getByTestId("start-board-cta"));
    asksForPlan(card.getByText("Postory node for n8n"));
    asksForPlan(card.getByText("Connect via MCP"));

    asksForPlan(within(tryCard("image")).getByTestId("start-try-hide"));
    expect(createIds()).toEqual(FIRST_TRIES);
    const section = within(screen.getByTestId("start-try"));
    fireEvent.click(section.getByRole("button", { name: "Automation" }));
    asksForPlan(section.getByRole("button", { name: "Choose channel" }));
    const links = section.getAllByRole("link");
    expect(links).toHaveLength(5);
    links.forEach(asksForPlan);
    expect(await requests.matching(/\/onboarding\//)).toHaveLength(0);
  });

  it("asks for the plan on the first post and on an optional step's Skip, writing nothing", async () => {
    const conn = { account_connected: true, connected_platforms: ["x"] };
    server.use(...reads(conn));
    const requests = captureRequests();
    const onTry = renderBand(makeLapsedUser());
    asksForPlan(within(await screen.findByTestId("start-lead")).getByRole("button", { name: /Write it/ }));
    expect(onTry).not.toHaveBeenCalled();

    server.use(...reads({ ...conn, first_post: true, ai_connected: true }));
    fireEvent.focus(window);
    await waitFor(() => expect(screen.getByTestId("start-lead")).toHaveAttribute("data-id", "voice"));
    asksForPlan(within(screen.getByTestId("start-lead")).getByRole("button", { name: "Skip" }));
    expect(screen.getByTestId("start-lead")).toHaveAttribute("data-id", "voice");
    expect(await requests.matching(/\/onboarding\//)).toHaveLength(0);
  });

  it("never records a finished setup, and answers a waiting approval without a plan", async () => {
    server.use(...reads(SET_UP, { approvals: [{ proposal_id: "p-1", kind: "publish", count: 1, expires_at: null }] }));
    const requests = captureRequests();
    renderBand(makeLapsedUser());
    fireEvent.click(within(await screen.findByTestId("start-strip-mcp-approval")).getByRole("link", { name: /Review/ }));
    expect(plans).not.toHaveBeenCalled();
    expect(await requests.matching(/start_setup_done/)).toHaveLength(0);
  });
});

describe("the strips", () => {
  it("puts a waiting AI-app approval on top, linked to it", async () => {
    server.use(...reads({}, { approvals: [{ proposal_id: "p-1", kind: "publish", count: 1, expires_at: null }] }));
    renderBand();

    const strip = await screen.findByTestId("start-strip-mcp-approval");
    expect(screen.getByTestId("start-band").firstElementChild).toBe(strip);
    expect(within(strip).getByRole("link", { name: /Review/ })).toHaveAttribute("href", "/ai-apps/approve?proposal=p-1");
  });
});

describe("before the email is confirmed", () => {
  it("leads with Confirm your email, the steps as a preview, asking nothing that answers 401", async () => {
    const requests = captureRequests();
    renderBand(makeUser({ is_email_verified: false }));

    const lead = screen.getByTestId("start-lead");
    expect(within(lead).getByRole("heading", { name: "Confirm your email" })).toBeInTheDocument();
    expect(within(lead).getByText("Before you start")).toBeInTheDocument();
    expect(rowIds()).toEqual(["connect", "post", "ai", "voice"]);
    expect(within(screen.getByTestId("start-panel")).queryByRole("button")).toBeNull();
    // Nothing works before it: no Hide on the lead, no tiles.
    expect(within(lead).queryByTestId("start-board-hide")).toBeNull();
    expect(tileIds()).toEqual([]);
    expect(await requests.matching(new RegExp(SETUP))).toHaveLength(0);
  });

  it("sends the link again from the lead, then says so", async () => {
    server.use(http.post(api("/api/auth/resend-verification"), () => HttpResponse.json({ message: "OK" })));
    const requests = captureRequests();
    renderBand(makeUser({ is_email_verified: false }));

    fireEvent.click(within(screen.getByTestId("start-lead")).getByRole("button", { name: /Send the link again/ }));
    const sent = await screen.findByRole("button", { name: /Sent\. Check your inbox\./ });
    expect(sent).toBeDisabled();
    expect(await requests.matching(/auth\/resend-verification/)).toHaveLength(1);
    expect(capture).toHaveBeenCalledWith("start_band_clicked", {
      block: "setup",
      entry_id: "verify",
      cta: "action",
      form: "lead",
    });
  });
});

describe("a typed-address X sign-up that has not confirmed it", () => {
  const stuck = (over = {}) => makeUser({ is_email_verified: false, email: "jon@gmial.com", can_change_email: true, ...over });

  it("names the address and changes it from the quiet second action", async () => {
    server.use(http.put(api("/api/auth/x/unverified-email"), () => HttpResponse.json({ message: "OK" })));
    const requests = captureRequests();
    renderBand(stuck());

    const lead = screen.getByTestId("start-lead");
    expect(within(lead).getByText(/Open the link we sent to jon@gmial\.com/)).toBeInTheDocument();
    expect(within(lead).getByRole("button", { name: /Send the link again/ })).toBeInTheDocument();
    fireEvent.click(within(lead).getByRole("button", { name: "Wrong address?" }));
    fireEvent.change(await screen.findByLabelText("New email"), { target: { value: "jon@gmail.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Send the link" }));

    await waitFor(() => expect(screen.queryByTestId("change-email-dialog")).toBeNull());
    expect(await requests.matching(/auth\/x\/unverified-email/)).toHaveLength(1);
  });

  it("leads with the bounce and offers only the change", () => {
    renderBand(stuck({ email_bounced: true }));

    const lead = screen.getByTestId("start-lead");
    expect(within(lead).getByRole("heading", { name: "Check your email address" })).toBeInTheDocument();
    expect(within(lead).getByRole("button", { name: /Change email/ })).toBeInTheDocument();
    expect(within(lead).queryByRole("button", { name: /Send the link again/ })).toBeNull();
  });

  it("offers no change to any other unverified account", () => {
    renderBand(stuck({ can_change_email: false }));

    expect(within(screen.getByTestId("start-lead")).queryByRole("button", { name: "Wrong address?" })).toBeNull();
  });
});

describe("the lead's loop", () => {
  it("pauses and plays from a disc in the tile's own chrome, above the scrim, never its CTA", async () => {
    const io = controllableIntersectionObserver();
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
    const onTry = vi.fn();
    const media = { ...MEDIA, create: { ...MEDIA.create, webm: "/videos/home/create.webm?v=abc" } };
    renderWith(<StartBand media={media} onTry={onTry} />, { auth: { user: makeUser({ is_email_verified: false }) } });

    const lead = screen.getByTestId("start-lead");
    act(() => io.trigger(true));
    const disc = within(lead).getByRole("button", { name: "Pause animation" });
    // Not inside the loop's pointer-less, scrim-covered layer: the tile's slot (no Hide X on this lead).
    expect(disc.closest(".sb-lead-media")).toBeNull();
    expect(disc.parentElement).toHaveClass("sb-lead-pause");
    expect(disc.parentElement).not.toHaveAttribute("data-x");

    pause.mockClear();
    fireEvent.click(disc);
    expect(pause).toHaveBeenCalledTimes(1);
    expect(within(lead).getByRole("button", { name: "Play animation" })).toBe(disc);
    // The visitor's pause holds when the tile comes back into view.
    play.mockClear();
    act(() => io.trigger(true));
    expect(play).not.toHaveBeenCalled();

    fireEvent.click(disc);
    expect(play).toHaveBeenCalledTimes(1);
    expect(disc).toHaveAccessibleName("Pause animation");
    expect(onTry).not.toHaveBeenCalled();
    expect(capture).not.toHaveBeenCalledWith("start_band_clicked", expect.anything());
  });
});
