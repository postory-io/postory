/**
 * `/app` — the agent's start page: one composer that starts an `agent` chat,
 * once per click, behind one loader; a free tool's text with the Fix & Format skill; arrival
 * `?from=` / `?prompt=`; a chip, a band card or an example seeds the composer, which
 * floats at the bottom once the hero scrolls away.
 *
 * `submit` awaits `GET /api/sessions/active-task` before it creates anything,
 * and `isCreating` is React state that only reaches the send button on the
 * next render. A second click inside that window used to get a second
 * `POST /api/sessions` through (prod: pairs of empty sessions a second apart).
 * The clicks are `fireEvent`, not `userEvent`: userEvent flushes microtasks
 * between events, which lets the first submit finish and hides the race.
 */
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import analytics from "@/lib/analytics";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { clearHomePrefill, peekHomePrefill, stashHomePrefill } from "@/components/start/homePrefill";
import { skillHandlers } from "@/test/msw/handlers/account";
import { resetAiImageModelsCache } from "@/components/media/useAiImageModels";
import { BillingLimitProvider } from "@/components/billing/BillingLimitProvider";
import { CalendarGateProvider } from "@/contexts/CalendarGateContext";
import { stubLocation } from "@/test/fakes/browser";
import { lapsedSubscription, metricUsage, usageFixture, usageMetrics } from "@/test/factories/billing";
import { balanceHandlers, usageHandlers } from "@/test/msw/handlers/billing";
import { makeLapsedUser, makeUser } from "@/test/factories/user";
import { makeConnector } from "@/test/factories/connectors";
import { networksCatalogWithout } from "@/test/factories/networks";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { makeSubscriptionReferenceData } from "@/test/factories/reference";
import { api } from "@/test/msw/base";
import { captureRequests, quietNetwork } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { setLimitErrorHandler } from "@/services/api";
import { mockRouter, setSearchParams } from "@/test/setup";

import en from "@/locales/en.json";

import { BAND_LOOPS, type BandMedia } from "./band/bandMedia";
import { TRY_STEPS, type TryStepId } from "./band/trySteps";
import { StartPage } from "./StartPage";
import { stashStartPhotos } from "./startPhotos";
import { stashStartDraft } from "./startDraft";
import { ACCOUNTS_WAIT_MS } from "./useStartComposer";
import { hintOf } from "@/test/support/hint";

const heldImage = vi.hoisted(() => ({ fill: null as null | ((fill: import("@/components/chat/imageMode/useComposerImageSettings").ComposerFill) => void) }));
vi.mock("@/components/chat/imageMode/useComposerImageSettings", async (original) => {
  const actual = await original<typeof import("@/components/chat/imageMode/useComposerImageSettings")>();
  return { ...actual, useComposerImageSettings: (...args: Parameters<typeof actual.useComposerImageSettings>) => {
    const settings = actual.useComposerImageSettings(...args);
    heldImage.fill = settings.fill;
    return settings;
  } };
});

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const MEDIA = Object.fromEntries(BAND_LOOPS.map((n) => [n, { poster: `/videos/home/${n}.webp?v=t` }])) as BandMedia;

vi.setConfig({ testTimeout: 30_000 });

const capture = vi.mocked(analytics.capture);

/** `GET /api/images/models`, which every verified render reads (the composer's image mode). */
const MODELS = {
  models: [
    { id: "google/gemini-nano-banana-3", label: "Nano Banana 3", price_credits: 14, price_credits_with_photos: 16, max_references: 3, match_aspects: ["1:1"] },
    { id: "xai/grok-imagine", label: "Grok Imagine", price_credits: 10, price_credits_with_photos: 10, max_references: 1, match_aspects: [] },
  ],
  default_model: "google/gemini-nano-banana-3", aspects: ["1:1", "4:5", "16:9"], match_aspects: ["1:1"], prompt_max: 2000,
};

/** Exactly `/api/sessions` — `/api/sessions/active-task` must not count. */
const CREATE = /\/api\/sessions$/;

async function createCount(requests: ReturnType<typeof captureRequests>): Promise<number> {
  const matched = await requests.matching(CREATE);
  return matched.filter((r) => r.method === "POST").length;
}

function baseHandlers() {
  return [
    http.get(api("/api/accounts"), () => HttpResponse.json({ connectors: [] })),
    http.get(api("/api/sessions/active-task"), () => HttpResponse.json({ sessions: [], limit: 3 })),
    http.get(api("/api/mcp/approvals"), () => HttpResponse.json({ items: [] })),
    ...balanceHandlers({ credits: { balance: 50, purchased_total: 0, spent_total: 0, spent_this_period: 0, cycle_capacity: null, packs: [] } }),
    http.get(api("/api/home/setup"), () =>
      HttpResponse.json({
        account_connected: true,
        connected_platforms: ["x", "threads"],
        voice_ready: true,
        voice_connection_id: null,
        ai_connected: true,
        first_post: true,
        key_pending: false,
        signup_method: "email",
        studio_scheduled: false,
        studio_link_used: false,
        studio_image_made: false,
        studio_video_made: false,
        character_made: false,
      }),
    ),
    http.get(api("/api/home/attention"), () =>
      HttpResponse.json({ accounts: [], attention: [], failed_replies: [], scope_connection_id: null }),
    ),
  ];
}

/** Setup done: "Try Postory" under the composer opens on its first chapter (its own tests: band/StartBand.test.tsx). */
const SET_UP = { onboarding_checklist: { start_setup_done: true } };

function renderStart(user = makeUser(SET_UP), strict = false) {
  return renderWith(<StartPage media={MEDIA} />, { auth: { user }, referenceData: true, reactStrictMode: strict });
}

async function send(text: string): Promise<HTMLElement> {
  const input = await screen.findByTestId("chat-composer");
  fireEvent.change(input, { target: { value: text } });
  fireEvent.click(await screen.findByTestId("chat-send"));
  return input;
}

const STARTING = "Starting a new chat…";

function expectComposerBack(input: HTMLElement) {
  expect(screen.queryByText(STARTING)).not.toBeInTheDocument();
  expect(input).toBeVisible();
}

async function expectNoToast() {
  const { toast } = await import("sonner");
  expect(toast).not.toHaveBeenCalled();
  expect(toast.error).not.toHaveBeenCalled();
}

const eventsNamed = (name: string) => capture.mock.calls.filter(([event]) => event === name);

/** The address bar as the browser holds it; the page strips `from` / `prompt` with history.replaceState. */
function openAt(path: string, params: Record<string, string>) {
  window.history.replaceState(null, "", path);
  setSearchParams(params);
}

beforeEach(() => {
  capture.mockClear();
  // Answered in every test. Unanswered, MSW fails the read, apiRequest retries the GET
  // after a pause, and that retry landed in the next test's captureRequests (an
  // unverified user's "asks nothing" saw it, 1 run in 4).
  server.use(http.get(api("/api/images/models"), () => HttpResponse.json(MODELS)));
  // The video models too: their read is per account and provider flags, so each test's user reads them
  // afresh, and an unanswered read's retry lands in the next test the same way.
  server.use(http.get(api("/api/videos/models"), () => HttpResponse.json({
    default_aspect: "9:16", default_model: "seedance-2-fast", models: [], prompt_max: 2000, ui_durations: [],
  })));
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
  // The page reads the models once per page: each test reads its own.
  resetAiImageModelsCache();
});

describe("starting a chat from the start page", () => {
  // The pack picker is a lazy root dialog: warm its chunk, or its import outlasts findBy's 1 s.
  beforeAll(() => import("@/components/providers/rootDialogs"), 30_000);

  it("creates one agent session for one click and opens it", async () => {
    server.use(...baseHandlers(), http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-new" })));
    const requests = captureRequests();

    renderStart();
    await send("Launch our analytics dashboard");

    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    expect(await createCount(requests)).toBe(1);
    const [create] = (await requests.matching(CREATE)).filter((r) => r.method === "POST");
    // `agent`: the graph gives a conversational turn the read tools and runs writing and scheduling as pipelines.
    expect(create.jsonBody).toMatchObject({ message: "Launch our analytics dashboard", studio_source: "agent" });
    expect(window.sessionStorage.getItem("pending_message_sess-new")).toBe("Launch our analytics dashboard");
    expect(eventsNamed("post_session_created")[0][1]).toMatchObject({ studio_mode: "agent", starter_used: false });
  });

  it("a send made before the accounts answered waits for them and writes for the resolved account", async () => {
    let answerAccounts!: () => void;
    const accountsAnswered = new Promise<void>((resolve) => { answerAccounts = resolve; });
    const account = makeConnector({ id: "conn-x", platform: "x" });
    server.use(
      // Ahead of baseHandlers' instant answer: the first matching handler answers.
      http.get(api("/api/accounts"), async () => {
        await accountsAnswered;
        return HttpResponse.json({ connectors: [account] });
      }),
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-new" })),
    );
    const requests = captureRequests();

    renderStart();
    await send("Write a post about our launch");
    // No chat without its account: the send is held (the loader shows), nothing is created yet.
    expect(await screen.findByText(STARTING)).toBeInTheDocument();
    expect(await createCount(requests)).toBe(0);

    answerAccounts();
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    expect(await createCount(requests)).toBe(1);
    const [create] = (await requests.matching(CREATE)).filter((r) => r.method === "POST");
    expect(create.jsonBody).toMatchObject({ message: "Write a post about our launch", social_connection_id: "conn-x" });
  });

  it("accounts that never answer hold that send no longer than ACCOUNTS_WAIT_MS", async () => {
    server.use(
      http.get(api("/api/accounts"), () => new Promise<Response>(() => {})),
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-new" })),
    );
    const requests = captureRequests();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderStart();
      await send("Write a post about our launch");
      expect(await screen.findByText(STARTING)).toBeInTheDocument();
      expect(await createCount(requests)).toBe(0);

      await act(async () => { await vi.advanceTimersByTimeAsync(ACCOUNTS_WAIT_MS); });
      await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
      expect(await createCount(requests)).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("gives the page over to the chat loader from the click until it navigates", async () => {
    let release!: () => void;
    const held = new Promise<void>((resolve) => { release = resolve; });
    server.use(
      ...baseHandlers(),
      http.post(api("/api/sessions"), async () => {
        await held;
        return HttpResponse.json({ id: "sess-new" });
      }),
    );

    renderStart();
    const input = await send("Launch our analytics dashboard");
    expect(screen.getByText(STARTING)).toBeInTheDocument();
    expect(input).not.toBeVisible();

    await act(async () => { release(); });
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    // Still the loader while the route changes: the chat page takes it over.
    expect(screen.getByText(STARTING)).toBeInTheDocument();
  });

  it("ignores a second click fired before the first submit resolves", async () => {
    server.use(...baseHandlers(), http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-new" })));
    const requests = captureRequests();

    renderStart();
    const input = await screen.findByTestId("chat-composer");
    fireEvent.change(input, { target: { value: "Launch our analytics dashboard" } });
    const submit = await screen.findByTestId("chat-send");
    fireEvent.click(submit);
    fireEvent.click(submit);

    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    expect(await createCount(requests)).toBe(1);
    expect(mockRouter.push).toHaveBeenCalledTimes(1);
  });

  it("re-arms after a failed create so the user can retry", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    let calls = 0;
    server.use(
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => {
        calls += 1;
        return calls === 1
          ? HttpResponse.json({ detail: "boom" }, { status: 500 })
          : HttpResponse.json({ id: "sess-new" });
      }),
    );

    renderStart();
    const input = await send("Launch our analytics dashboard");
    // A server error's detail is never shown: the generic line.
    await waitFor(() => expect(screen.getByText("Couldn’t start this chat. Please try again.")).toBeInTheDocument());
    expect(screen.queryByText("boom")).toBeNull();
    // Why it was refused, as a code alone: never the message or the error's words.
    expect(eventsNamed("start_send_failed")).toEqual([["start_send_failed", { reason: "error" }]]);
    expectComposerBack(input);
    expect(input).toHaveValue("Launch our analytics dashboard");
    await expectNoToast();

    fireEvent.click(await screen.findByTestId("chat-send"));
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    expect(eventsNamed("start_send_failed")).toHaveLength(1);
  });

  it("tells an unverified user to verify, keeps the text and asks nothing that answers 401", async () => {
    server.use(...baseHandlers(), http.post(api("/api/sessions"), () => HttpResponse.json({ id: "unexpected" })));
    const requests = captureRequests();

    renderStart(makeUser({ is_email_verified: false }));

    const input = await send("Launch our analytics dashboard");
    expect(
      await screen.findByText("Verify your email to start a chat. Use Resend above to get a new link."),
    ).toBeInTheDocument();
    expectComposerBack(input);
    expect(input).toHaveValue("Launch our analytics dashboard");
    expect(await createCount(requests)).toBe(0);
    // Each answers 401 to an unverified email: the page never asks.
    expect(await requests.matching(/\/api\/sessions\/active-task/)).toHaveLength(0);
    expect(await requests.matching(/\/api\/images\/models/)).toHaveLength(0);
    expect(await requests.matching(/\/api\/accounts/)).toHaveLength(0);
    expect(eventsNamed("start_send_failed")).toEqual([["start_send_failed", { reason: "email_not_verified" }]]);
    await expectNoToast();
  });



  it("lets a chat on a local subscription start at 0 credits: it costs nothing", async () => {
    localStorage.setItem("chatInputPreferences", JSON.stringify({ version: 21,
      selectedMode: { slug: "auto", name: "Auto" }, selectedModel: { slug: "claude-subscription", name: "Claude Opus 5.6 (subscription)", picked: true }, selectedLanguages: [] }));
    server.use(
      ...baseHandlers(),
      ...usageHandlers(usageFixture({ metrics: usageMetrics({ credits: metricUsage(100, 100) }) })),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sub-chat" })),
    );
    const requests = captureRequests();

    renderWith(<StartPage media={MEDIA} />, {
      auth: { user: makeUser(SET_UP) },
      referenceData: { data: makeSubscriptionReferenceData({ claude: "ready" }) },
      wrappers: [CalendarGateProvider],
    });
    const input = await screen.findByTestId("chat-composer");
    await waitFor(() => expect(screen.getByRole("button", { name: /Claude Opus 5.6 \(subscription\)/ })).toBeInTheDocument());
    expect(screen.queryByTestId("start-out-of-credits")).not.toBeInTheDocument();
    fireEvent.change(input, { target: { value: "Launch our analytics dashboard" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => expect(mockRouter.push).toHaveBeenCalled());
    expect(await createCount(requests)).toBe(1);
  });



  it("shows the concurrency limit inline and keeps the text", async () => {
    server.use(
      http.get(api("/api/sessions/active-task"), () =>
        HttpResponse.json({
          sessions: ["a", "b", "c"].map((id) => ({ session_id: id, task_id: `task-${id}` })),
          limit: 3,
        }),
      ),
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "unexpected" })),
    );
    const requests = captureRequests();

    renderStart();
    const input = await send("Launch our analytics dashboard");
    expect(
      await screen.findByText("Limit of 3 chats running at once reached. Please wait for one to finish."),
    ).toBeInTheDocument();
    expect(eventsNamed("start_send_failed")).toEqual([["start_send_failed", { reason: "concurrency" }]]);
    expectComposerBack(input);
    expect(input).toHaveValue("Launch our analytics dashboard");
    expect(await createCount(requests)).toBe(0);
    await expectNoToast();
  });

  it("writes for the next account when the stored one is on a network closed to the user", async () => {
    // A demoted reviewer: Instagram still connected and stored as the main account, absent from the catalog.
    setNetworksCatalog(networksCatalogWithout("instagram"));
    localStorage.setItem("chatInputPreferences", JSON.stringify({
      version: 21, selectedMode: { slug: "auto", name: "Auto" }, selectedPostType: null, selectedLength: null,
      selectedModel: null, selectedLanguages: [], selectedConnectionId: "conn-ig", extraConnectionIds: [],
    }));
    server.use(
      http.get(api("/api/accounts"), () => HttpResponse.json({
        connectors: [
          makeConnector({ id: "conn-ig", platform: "instagram", platform_username: "qa.ig" }),
          makeConnector({ id: "conn-x", platform: "x", platform_username: "acme" }),
        ],
      })),
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-new" })),
    );
    const requests = captureRequests();

    renderStart();
    // Not offered either: the picker holds the X account alone.
    await waitFor(() => expect(screen.getByTestId("composer-account-stack")).toHaveAccessibleName("New posts go to @acme"));
    await send("Write one short post about rainy days");
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    const [create] = (await requests.matching(CREATE)).filter((r) => r.method === "POST");
    expect(create.jsonBody).toMatchObject({ social_connection_id: "conn-x", social_connection_ids: ["conn-x"] });
    localStorage.clear();
  });

  it("names a plan-limit refusal in words, never its JSON detail", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    server.use(
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => HttpResponse.json(
        { detail: { code: "connection_suspended", metric: "social_accounts", current: 6, limit: 4, plan: "free", upgrade_message: "x" } },
        { status: 429 },
      )),
    );

    renderStart();
    const input = await send("Launch our analytics dashboard");
    expect(await screen.findByTestId("start-composer-error")).toHaveTextContent(/^Limit reached$/);
    expect(screen.queryByText(/social_accounts/)).not.toBeInTheDocument();
    expect(input).toHaveValue("Launch our analytics dashboard");
    expect(eventsNamed("start_send_failed")).toEqual([["start_send_failed", { reason: "limit" }]]);
  });

  it.each([
    ["credits gone between the page and the send", 429, { code: "credit_limit", metric: "credits", current: 0, limit: 0, plan: "free", upgrade_message: "x" }, "out_of_credits"],
    ["the account's ceiling of chats", 429, "You have reached the maximum of 500 chats.", "limit"],
    ["too many skills", 422, { code: "skill_limit_reached" }, "limit"],
    ["an unverified email the page took for verified", 401, { code: "email_not_verified" }, "email_not_verified"],
  ])("names a refused start by a code alone: %s", async (_case, status, detail, reason) => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    server.use(
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => HttpResponse.json({ detail }, { status })),
    );

    renderStart();
    await send("Launch our analytics dashboard");
    await waitFor(() => expect(eventsNamed("start_send_failed")).toEqual([["start_send_failed", { reason }]]));
  });

  it("does not create an empty chat", async () => {
    server.use(...baseHandlers(), http.post(api("/api/sessions"), () => HttpResponse.json({ id: "unexpected" })));
    const requests = captureRequests();

    renderStart();
    const submit = await screen.findByTestId("chat-send");
    expect(submit).toBeDisabled();
    fireEvent.click(submit);
    expect(await createCount(requests)).toBe(0);
  });
});

describe("image settings on the start page", () => {
  it("the first message is a normal one that carries the image settings to the chat page", async () => {
    server.use(
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-img" })),
    );
    const requests = captureRequests();
    renderStart();
    const input = await screen.findByTestId("chat-composer");
    const placeholder = input.getAttribute("placeholder");
    fireEvent.click(await screen.findByTestId("chat-image-mode"));
    const panel = await screen.findByTestId("chat-image-popover");
    // Settings alone: no prompt, no dialog, no "where" before there is a chat.
    expect(panel.querySelector("textarea")).toBeNull();
    expect(screen.queryByTestId("ai-image-dialog")).toBeNull();
    expect(within(panel).queryByTestId("ai-image-where")).toBeNull();
    fireEvent.click(await within(panel).findByRole("radio", { name: "Grok Imagine" }));
    fireEvent.click(within(panel).getByRole("radio", { name: "Wide 16:9" }));
    expect(screen.queryByTestId("chat-image-chip")).toBeNull();
    expect(input).toHaveAttribute("placeholder", placeholder);
    await waitFor(() => expect(screen.getByTestId("chat-image-mode")).toHaveAttribute("data-changed"));
    fireEvent.change(input, { target: { value: "Write a post about limes and create an image for it" } });
    fireEvent.click(screen.getByTestId("chat-send"));

    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-img"));
    const [create] = (await requests.matching(CREATE)).filter((r) => r.method === "POST");
    expect(create.jsonBody).toMatchObject({ message: "Write a post about limes and create an image for it", studio_source: "agent" });
    // The chat page sends it as the first message, with these image settings.
    expect(window.sessionStorage.getItem("pending_message_sess-img")).toBe("Write a post about limes and create an image for it");
    expect(JSON.parse(window.sessionStorage.getItem("pending_image_defaults_sess-img") ?? "null"))
      .toEqual({ model: "xai/grok-imagine", aspect: "16:9", aspectPicked: true });
    expect(window.sessionStorage.getItem("pending_image_sess-img")).toBeNull();
    expect(eventsNamed("post_session_created")[0][1]).not.toHaveProperty("first_turn");
    expect(capture).toHaveBeenCalledWith("ai_image_opened", { source: "composer_start", mode: "composer", photos_prefilled: false });
  });
});

const POST_FORMAT_SKILL = {
  id: "skill-pf", name: "Fix & Format", slug: "fix-format", description: "", instructions: "Format it.",
  kind: "post", always: false, is_default: true, enabled: true, order: 0, last_used_at: null,
  created_at: "2026-11-29T00:00:00Z", updated_at: "2026-11-29T00:00:00Z",
};

describe("a free tool's text", () => {
  it("lands in the composer with /fix-format picked and focused, unsent; Send applies the skill and clears it", async () => {
    server.use(
      ...baseHandlers(),
      ...skillHandlers({ skills: [POST_FORMAT_SKILL] }),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-fmt" })),
    );
    const requests = captureRequests();
    stashHomePrefill("My post\n\nline two");
    renderStart(makeUser(SET_UP), true);

    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("/fix-format My post\n\nline two"));
    await waitFor(() => expect(screen.getByTestId("chat-composer")).toHaveFocus());
    // Kept for any other tab (the verify round trip) until a send.
    expect(peekHomePrefill()).toBe("My post\n\nline two");
    expect(await createCount(requests)).toBe(0);
    expect(await requests.matching(/\/api\/assistant\/edit/)).toHaveLength(0);

    fireEvent.click(await screen.findByTestId("chat-send"));
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-fmt"));
    const [create] = (await requests.matching(CREATE)).filter((r) => r.method === "POST");
    expect((create.jsonBody as { skill_ids?: string[] }).skill_ids).toEqual(["skill-pf"]);
    // Handed to the chat's first bubble, which colours it at once.
    expect(JSON.parse(window.sessionStorage.getItem("pending_slugs_sess-fmt")!)).toEqual({ skills: ["fix-format"], elements: [] });
    expect(peekHomePrefill()).toBeNull();
  });

  it("a site example's prompt goes in as written, with no skill, unsent", async () => {
    server.use(...baseHandlers());
    stashHomePrefill("A 10 s vertical product video of a coffee pour", "video");
    renderStart();

    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("A 10 s vertical product video of a coffee pour"));
    expect(peekHomePrefill()).toBe("A 10 s vertical product video of a coffee pour");
  });

  it("back from Checkout, the saved draft wins; the stash stays for a later visit", async () => {
    server.use(...baseHandlers());
    stashHomePrefill("Tool text");
    stashStartDraft("My edited draft");
    openAt("/app?credits=cancel", { credits: "cancel" });
    renderStart();

    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("My edited draft"));
    expect(peekHomePrefill()).toBe("Tool text");
  });

  it("a ?prompt= link wins, and its prompt is seeded; the stash stays", async () => {
    server.use(...baseHandlers());
    stashHomePrefill("Tool text");
    openAt("/app?prompt=Fix+my+bio", { prompt: "Fix my bio" });
    renderStart();

    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("Fix my bio"));
    await waitFor(() => expect(window.location.search).toBe(""));
    expect(peekHomePrefill()).toBe("Tool text");
  });

  it("a ?prompt= link with a Checkout draft: the draft wins and stays the only seed", async () => {
    server.use(...baseHandlers());
    stashHomePrefill("Tool text");
    stashStartDraft("My edited draft");
    openAt("/app?credits=cancel&prompt=Fix+my+bio", { credits: "cancel", prompt: "Fix my bio" });
    renderStart();

    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("My edited draft"));
    expect(peekHomePrefill()).toBe("Tool text");
  });

  it("an unverified tab shows it, and the tab the verify link opens shows it too", async () => {
    server.use(...baseHandlers());
    stashHomePrefill("My post");
    const first = renderStart(makeUser({ is_email_verified: false }));
    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("/fix-format My post"));
    first.unmount();

    renderStart(makeUser(SET_UP));
    const verified = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(verified.value).toBe("/fix-format My post"));
    expect(peekHomePrefill()).toBe("My post");
  });
});

/** A "Try Postory" card's button, by its step id (a step of the chapter it opens on: the first with one open). */
async function tryCard(id: TryStepId) {
  const card = (await screen.findAllByTestId("start-try-card")).find((c) => c.getAttribute("data-id") === id)!;
  fireEvent.click(within(card).getByTestId("start-try-go"));
}
/** A step's ask as the app words it (it reads en.json). */
const askOf = (id: TryStepId) => (en as Record<string, string>)[TRY_STEPS.find((s) => s.id === id)!.prompt.id as string];

describe("chips, band cards and examples", () => {
  it("seed an empty composer with their prompt, and replace only their own seed", async () => {
    server.use(...baseHandlers(), http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-new" })));
    renderStart();
    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;

    await tryCard("plan");
    const plan = askOf("plan");
    await waitFor(() => expect(composer.value).toBe(plan));
    // A real case, sent as it is: the caret after it, nothing selected to replace.
    await waitFor(() => expect([composer.selectionStart, composer.selectionEnd]).toEqual([plan.length, plan.length]));
    const example = screen.getAllByTestId("start-gallery-item").find((li) => li.getAttribute("data-id") === "g07")!;
    fireEvent.click(within(example).getByRole("button", { name: "Recreate" }));
    await waitFor(() => expect(composer.value).toBe("Show my new glaze tests with a photo and ask which one to make."));

    // The user's own words are never replaced.
    fireEvent.change(composer, { target: { value: "My own idea" } });
    await tryCard("youtube");
    expect(composer.value).toBe("My own idea");

    fireEvent.click(await screen.findByTestId("chat-send"));
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    expect(eventsNamed("post_session_created")[0][1]).toMatchObject({ starter_used: true });
    expect(eventsNamed("studio_starter_used").map((c) => (c[1] as { scene: string }).scene)).toEqual([
      "band-try-this-plan",
      "gallery-g07",
    ]);
    // The band's seed was replaced before the send: not its send.
    expect(eventsNamed("start_band_prompt_sent")).toHaveLength(0);
  });

  it("counts a band prompt's send, edited or not, and puts the caret after a seeded link", async () => {
    server.use(
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-new" })),
      http.patch(api("/api/auth/onboarding/flag/start_tried_youtube"), () => HttpResponse.json({ message: "OK" })),
    );
    const requests = captureRequests();
    renderStart();
    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;

    await tryCard("youtube");
    const youtube = askOf("youtube");
    expect(youtube).toMatch(/https:\/\/www\.youtube\.com\/\S+$/);
    await waitFor(() => expect(composer.value).toBe(youtube));
    // Its link is a real video, sent as it is: the caret after it, nothing selected.
    await waitFor(() => expect([composer.selectionStart, composer.selectionEnd]).toEqual([youtube.length, youtube.length]));
    fireEvent.change(composer, { target: { value: youtube.replace(/https:\S+$/, "youtu.be/abc") } });

    fireEvent.click(await screen.findByTestId("chat-send"));
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    await waitFor(async () => expect(await requests.matching("/api/auth/onboarding/flag/start_tried_youtube")).toHaveLength(1));
    expect(eventsNamed("start_band_prompt_sent").map((c) => c[1])).toEqual([
      { block: "try-this", entry_id: "youtube", edited: true },
    ]);
  });

  it("an example with a link seeds its prompt with the link selected, for the user's own", async () => {
    server.use(...baseHandlers());
    renderStart();
    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;

    const example = (await screen.findAllByTestId("start-gallery-item")).find((li) => li.getAttribute("data-id") === "g06")!;
    fireEvent.click(within(example).getByRole("button", { name: "Recreate" }));
    await waitFor(() => expect(composer.value).toBe("Write a post about this article: https://quillpike.app/changelog"));
    await waitFor(() =>
      expect(composer.value.slice(composer.selectionStart, composer.selectionEnd)).toBe("https://quillpike.app/changelog"),
    );
  });

  it("keeps photo sources available from an own-photo example without quick-action chips or sending", async () => {
    server.use(...baseHandlers());
    const requests = captureRequests();
    renderStart();
    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;

    expect(screen.queryByTestId("start-caption-photo")).toBeNull();
    expect(screen.queryByTestId("start-format-text")).toBeNull();

    const example = screen.getAllByTestId("start-gallery-item").find((li) => li.getAttribute("data-id") === "g10")!;
    fireEvent.click(within(example).getByRole("button", { name: "Recreate" }));
    await waitFor(() => expect(composer.value).toBe("Write a caption for this sunrise hike photo, with 3 hashtags."));
    const menu = await screen.findByTestId("chat-attach-menu");
    expect(within(menu).getByRole("menuitem", { name: "From device" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "From library" })).toBeInTheDocument();
    expect(await createCount(requests)).toBe(0);
  });

  it("fill the composer in view mode too; nothing is sent", async () => {
    server.use(...baseHandlers());
    const requests = captureRequests();
    renderStart(makeLapsedUser(SET_UP));
    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    const example = (await screen.findAllByTestId("start-gallery-item")).find((li) => li.getAttribute("data-id") === "g10")!;
    fireEvent.click(within(example).getByRole("button", { name: "Recreate" }));
    await waitFor(() => expect(composer.value).toContain("Write a caption"));
    expect(await createCount(requests)).toBe(0);
  });

  it("a Try step in view mode asks for the plan, pressed or arrived at, and leaves the composer alone", async () => {
    server.use(...baseHandlers(), ...balanceHandlers({ subscription: lapsedSubscription() }));
    const plans = vi.fn();
    setLimitErrorHandler(plans);
    setSearchParams("try=thread");
    renderStart(makeLapsedUser(SET_UP));
    await waitFor(() => expect(plans).toHaveBeenCalledTimes(1));
    await tryCard("plan");
    expect(plans).toHaveBeenCalledTimes(2);
    expect(plans).toHaveBeenLastCalledWith({ code: "subscription_required" });
    expect(await screen.findByTestId("chat-composer")).toHaveValue("");
    setLimitErrorHandler(null);
  });
});

describe("the floating composer", () => {
  const RealIO = globalThis.IntersectionObserver;
  let fire: ((entry: Partial<IntersectionObserverEntry>) => void)[] = [];
  beforeEach(() => {
    fire = [];
    globalThis.IntersectionObserver = class {
      constructor(cb: IntersectionObserverCallback) {
        fire.push((entry) => cb([entry as IntersectionObserverEntry], this as never));
      }
      observe() {}
      unobserve() {}
      disconnect() {}
      takeRecords() {
        return [];
      }
      root = null;
      rootMargin = "";
      thresholds = [];
    } as never;
  });
  afterEach(() => {
    globalThis.IntersectionObserver = RealIO;
  });

  it("floats the same composer, text and all, once the hero scrolls away, and puts it back", async () => {
    // The visibility callback also brings the example clips into view. jsdom has no media player.
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
    server.use(...baseHandlers());
    renderStart();
    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    fireEvent.change(composer, { target: { value: "Half a thought" } });
    const host = screen.getByTestId("start-composer").parentElement!;
    expect(host).toHaveAttribute("data-floating", "false");

    act(() => fire.forEach((f) => f({ isIntersecting: false, boundingClientRect: { top: -400 } as DOMRectReadOnly })));
    await waitFor(() => expect(host).toHaveAttribute("data-floating", "true"));
    expect(screen.getByTestId("chat-composer")).toBe(composer);
    expect(composer.value).toBe("Half a thought");
    expect(screen.queryByTestId("start-caption-photo")).toBeNull();

    act(() => fire.forEach((f) => f({ isIntersecting: true, boundingClientRect: { top: 120 } as DOMRectReadOnly })));
    await waitFor(() => expect(host).toHaveAttribute("data-floating", "false"));
    expect(screen.getByTestId("chat-composer")).toBe(composer);
  });
});

describe("arrival on /app", () => {

  it("puts a ?prompt= in the composer unsent and focused, under StrictMode, and strips it", async () => {
    server.use(...baseHandlers());
    openAt("/app?prompt=hello&utm_source=x", { prompt: "  hello  ", utm_source: "x" });
    renderStart(makeUser(SET_UP), true);

    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("hello"));
    await waitFor(() => expect(composer).toHaveFocus());
    expect(composer.selectionStart).toBe(composer.value.length);
    await waitFor(() => expect(window.location.search).toBe("?utm_source=x"));
    expect(mockRouter.push).not.toHaveBeenCalled();
  });

  it("attaches the library files the Media page sent, once under StrictMode, and sends them with the first message", async () => {
    server.use(
      ...baseHandlers(),
      http.post(api("/api/chat-attachments/from-library"), async ({ request }) => {
        const { asset_id } = (await request.json()) as { asset_id: string };
        return HttpResponse.json({ id: `photo-${asset_id}`, url: `https://cdn.test/${asset_id}.jpg`, mime_type: "image/jpeg", file_size: 10, width: 4, height: 3 });
      }),
      http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-new" })),
    );
    const requests = captureRequests();
    stashStartPhotos([
      { id: "a1", file_name: "one.jpg", url: "https://cdn.test/u/a1.jpg", media_type: "image" },
      { id: "a2", file_name: "two.jpg", url: "https://cdn.test/u/a2.jpg", media_type: "image" },
    ]);
    renderStart(makeUser(SET_UP), true);

    await waitFor(async () => expect((await requests.matching("/api/chat-attachments/from-library")).map((r) => r.jsonBody))
      .toEqual([{ asset_id: "a1" }, { asset_id: "a2" }]));
    expect(window.sessionStorage.getItem("postory.startPhotos")).toBeNull();
    await send("Write a post for these");
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    expect(JSON.parse(window.sessionStorage.getItem("pending_attachments_sess-new") ?? "[]").map((p: { id: string }) => p.id))
      .toEqual(["photo-a1", "photo-a2"]);
  });

  it("puts the message typed before Buy credits back when Checkout returns to Home", async () => {
    server.use(...baseHandlers());
    window.sessionStorage.setItem("postory.startDraft", "Launch our analytics dashboard");
    openAt("/app?credits=cancel", { credits: "cancel" });
    renderStart(makeUser(SET_UP), true);

    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("Launch our analytics dashboard"));
    expect(window.sessionStorage.getItem("postory.startDraft")).toBeNull();
    expect(mockRouter.push).not.toHaveBeenCalled();
  });

  it("leaves a stashed message alone on a visit that is no Checkout return", async () => {
    server.use(...baseHandlers());
    window.sessionStorage.setItem("postory.startDraft", "Launch our analytics dashboard");
    openAt("/app", {});
    renderStart(makeUser(SET_UP), true);

    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    expect(composer.value).toBe("");
    window.sessionStorage.removeItem("postory.startDraft");
  });

  it("caps a long prompt", async () => {
    server.use(...baseHandlers());
    openAt("/app?prompt=x", { prompt: "a".repeat(800) });
    renderStart();

    const composer = (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
    await waitFor(() => expect(composer.value).toBe("a".repeat(500)));
    await waitFor(() => expect(window.location.search).toBe(""));
  });

  it("ignores a from outside the whitelist", async () => {
    server.use(...baseHandlers(), http.post(api("/api/sessions"), () => HttpResponse.json({ id: "sess-new" })));
    openAt("/app?from=newsletter", { from: "newsletter" });
    renderStart();
    await send("Launch week recap");
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));

    expect(eventsNamed("studio_entry")).toEqual([]);
    expect(window.location.search).toBe("?from=newsletter");
    expect(eventsNamed("post_session_created")[0][1]).toMatchObject({ entry_from: null });
  });
});

// What needs attention is the top bar's notices chip now (TopBarNotices.test.tsx).
describe("the unsent message across a reload", () => {
  const composerField = async () => (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
  /** Home's composer after a reload of this tab (StrictMode, as dev runs it). */
  async function reload(view: { unmount: () => void }, user: ReturnType<typeof makeUser>) {
    view.unmount();
    const again = renderStart(user, true);
    return { ...again, field: await composerField() };
  }
  let me: ReturnType<typeof makeUser>;
  beforeEach(() => {
    me = makeUser(SET_UP);
  });

  it("comes back typed, to its user alone, until the field is cleared", async () => {
    server.use(...baseHandlers());
    const first = renderStart(me);
    fireEvent.change(await composerField(), { target: { value: "My half-typed idea" } });
    const second = await reload(first, me);
    expect(second.field.value).toBe("My half-typed idea");
    const other = await reload(second, makeUser({ ...SET_UP, id: "someone-else" }));
    expect(other.field.value).toBe("");
    const third = await reload(other, me);
    expect(third.field.value).toBe("My half-typed idea");
    fireEvent.change(third.field, { target: { value: "" } });
    expect((await reload(third, me)).field.value).toBe("");
  });

  it("a send that started its chat clears it; one that was refused keeps it", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    let calls = 0;
    server.use(
      ...baseHandlers(),
      http.post(api("/api/sessions"), () => {
        calls += 1;
        return calls === 1 ? HttpResponse.json({ detail: "boom" }, { status: 500 }) : HttpResponse.json({ id: "sess-new" });
      }),
    );
    const first = renderStart(me);
    const input = await send("Launch our analytics dashboard");
    await waitFor(() => expect(input).toHaveValue("Launch our analytics dashboard"));
    await screen.findByText("Couldn’t start this chat. Please try again.");
    const second = await reload(first, me);
    expect(second.field.value).toBe("Launch our analytics dashboard");

    fireEvent.click(await screen.findByTestId("chat-send"));
    await waitFor(() => expect(mockRouter.push).toHaveBeenCalledWith("/studio/sess-new"));
    expect((await reload(second, me)).field.value).toBe("");
  });

  it("a reload while the chat is still starting keeps it", async () => {
    server.use(http.get(api("/api/accounts"), () => new Promise<Response>(() => {})), ...baseHandlers());
    const first = renderStart(me);
    await send("Launch our analytics dashboard");
    await screen.findByText(STARTING);
    expect((await reload(first, me)).field.value).toBe("Launch our analytics dashboard");
  });

  it.each([
    ["a ?prompt= link", "My half-typed idea", () => openAt("/app?prompt=Fix+my+bio", { prompt: "Fix my bio" }), "Fix my bio"],
    ["a free tool's text", "My half-typed idea", () => stashHomePrefill("Tool text"), "/fix-format Tool text"],
    ["the Checkout draft", "Bought credits for this", () => {
      stashStartDraft("Bought credits for this");
      openAt("/app?credits=cancel", { credits: "cancel" });
    }, "Bought credits for this"],
  ])("%s wins over it; the next reload has %s", async (_, kept, arrive, seeded) => {
    server.use(...baseHandlers());
    const first = renderStart(me);
    fireEvent.change(await composerField(), { target: { value: "My half-typed idea" } });
    arrive();
    const second = await reload(first, me);
    await waitFor(() => expect(second.field.value).toBe(seeded));
    // Gone with that visit: the link's query, the Checkout return, a stash sent from another tab.
    clearHomePrefill();
    openAt("/app", {});
    expect((await reload(second, me)).field.value).toBe(kept);
  });

  it("a prompt the page put there is kept only once edited", async () => {
    server.use(...baseHandlers());
    const first = renderStart(me);
    await composerField();
    await tryCard("plan");
    await waitFor(async () => expect((await composerField()).value).toBe(askOf("plan")));
    const second = await reload(first, me);
    expect(second.field.value).toBe("");
    await tryCard("plan");
    await waitFor(() => expect(second.field.value).toBe(askOf("plan")));
    fireEvent.change(second.field, { target: { value: "Plan 3 posts" } });
    expect((await reload(second, me)).field.value).toBe("Plan 3 posts");
  });
});

describe("MCP approvals on the start page", () => {
  it("asks nothing of the MCP approvals while the email is unverified (the endpoint answers 401)", async () => {
    server.use(...baseHandlers());
    const requests = captureRequests();
    const { unmount } = renderStart(makeUser({ is_email_verified: false }));
    await screen.findByTestId("chat-composer");
    expect(await requests.matching(/\/api\/mcp\/approvals/)).toHaveLength(0);
    unmount();

    renderStart();
    await waitFor(async () => expect(await requests.matching(/\/api\/mcp\/approvals/)).not.toHaveLength(0));
  });
});

// An X signup with a typed email is unverified until the mail is
// clicked, and every read refused to it (401 'Email not verified') is an error on
// each visit. The page asks only what serves a signed-in user in any
// verification state (the gate "user" in back's expected_gates.py) — the
// network catalog included, which a closed connect modal mounts (setup.ts
// primes it, so here it is not fetched at all) — and the site's public examples (no login at all).
const SERVES_UNVERIFIED = new Set(["/api/networks", "/api/public/showcase"]);

describe("an unverified email on the start page", () => {
  it("asks nothing that refuses an unverified email", async () => {
    server.use(...baseHandlers());
    await quietNetwork();
    const requests = captureRequests();
    renderStart(makeUser({ is_email_verified: false }));
    await screen.findByTestId("chat-composer");
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    const paths = [...new Set((await requests.all()).map((r) => r.path))];
    expect(paths.filter((p) => !SERVES_UNVERIFIED.has(p))).toEqual([]);
  });
});
