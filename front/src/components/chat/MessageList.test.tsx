/**
 * `MessageList` is a discriminated-union renderer: one wrong branch and a whole
 * class of message silently disappears from the chat. These cases pin the
 * per-type rendering, the pending-bubble fork (plan-limit upsell vs red
 * failure), and the tip insertion point.
 *
 * The tip engine is mocked here on purpose: it is probabilistic and it fetches.
 * Its selection logic has its own suite (`tips/tipSelection.test.ts`); this file
 * only pins where the chosen tip lands and how `TipBubble` renders it. Everything
 * else is real.
 *
 * And §3.3.
 */
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { renderWithAuth } from "@/test/render/auth";
import { fireEvent, screen, userEvent, waitFor, within } from "@/test/render";
import { stubClipboard } from "@/test/fakes/browser";
import { backendIso } from "@/test/support/time";
import type { ChatMessage, KbSourceRef } from "@/types/session";

import { MessageList, type PendingMessage } from "./MessageList";
import { TIPS, type TipDefinition } from "./tips/tipDefinitions";

const tipEngine = vi.hoisted(() => ({
  activeTip: null as TipDefinition | null,
  tipInsertIndex: null as number | null,
  dismissTip: vi.fn(),
}));
vi.mock("./tips/useTipEngine", () => ({
  useTipEngine: () => tipEngine,
}));

const TS = backendIso();

const msg = {
  user: (content: string): ChatMessage => ({ type: "user", content, timestamp: TS }),
  agent: (content: string, extra: Partial<ChatMessage> = {}): ChatMessage => ({
    type: "agent",
    content,
    timestamp: TS,
    ...extra,
  }),
  thought: (content: string): ChatMessage => ({ type: "thought", content, timestamp: TS }),
  error: (content: string): ChatMessage => ({ type: "error", content, timestamp: TS }),
  tool: (toolName: string): ChatMessage => ({
    type: "tool_call",
    content: toolName,
    toolName,
    timestamp: TS,
  }),
};

describe("a user message's elements", () => {
  it("draws the @slugs its data names in colour — deleted since or not — and no other", () => {
    const named = { ...msg.user("About @brand-name, $TSLA and @logo"), elementsUsed: [{ id: "b1", slug: "brand-name", name: "Brand name" }] };
    renderWithAuth(<MessageList messages={[named]} />);
    expect(screen.getAllByTestId("skill-text").map((el) => el.textContent)).toEqual(["@brand-name"]);
    expect(screen.getByTestId("user-message-text")).toHaveTextContent(/^About @brand-name, \$TSLA and @logo$/);
  });

  it("draws the user's connectors' @slugs in colour too, no handle", () => {
    const named = { ...msg.user("From @notion for @brand-name, cc @elon"), elementsUsed: [{ id: "b1", slug: "brand-name", name: "Brand name" }] };
    renderWithAuth(<MessageList messages={[named]} connectorSlugs={new Set(["notion"])} />);
    expect(screen.getAllByTestId("skill-text").map((el) => el.textContent)).toEqual(["@notion", "@brand-name"]);
  });
});

describe("a sent message's skills", () => {
  it("stay in colour once its saved message replaces the bubble, then as its reply applied them", () => {
    const coloured = () => screen.queryAllByTestId("skill-text").map((el) => el.textContent);
    const pending = pendingMsg({ content: "/hook-first go", clientTurnId: "t1", skillSlugs: new Set(["hook-first"]) });
    const saved = { ...msg.user("/hook-first go"), clientTurnId: "t1" };
    const { rerender } = renderWithAuth(<MessageList messages={[]} pendingMessage={pending} isProcessing />);
    expect(coloured()).toEqual(["/hook-first"]);
    rerender(<MessageList messages={[saved]} pendingMessage={null} isProcessing />);
    expect(coloured()).toEqual(["/hook-first"]);
    // Over, and the reply applied none: as a reload shows it.
    rerender(<MessageList messages={[saved, msg.agent("Done")]} pendingMessage={null} isProcessing={false} />);
    expect(coloured()).toEqual([]);
    rerender(<MessageList messages={[saved, msg.agent("Done", { skillsUsed: [{ id: "s1", slug: "hook-first", name: "Hook first", auto: false }] })]} pendingMessage={null} isProcessing={false} />);
    expect(coloured()).toEqual(["/hook-first"]);
  });
});

function pendingMsg(overrides: Partial<PendingMessage> = {}): PendingMessage {
  return { content: "hi there", timestamp: TS, ...overrides };
}

function kbSource(overrides: Partial<KbSourceRef> = {}): KbSourceRef {
  return {
    sourceId: `s-${Math.random().toString(36).slice(2, 8)}`,
    title: "Doc",
    url: "https://postory.io/docs",
    tags: [],
    ...overrides,
  };
}

beforeEach(() => {
  tipEngine.activeTip = null;
  tipEngine.tipInsertIndex = null;
  // Link previews are a separate concern (LinkPreviewCard.test.tsx); 404 keeps
  // them out of every assertion here.
  server.use(http.get(api("/api/link-preview"), () => new HttpResponse(null, { status: 404 })));
});

describe("MessageList — message types", () => {
  it("a direct file link the user pasted plays in their bubble, with no preview card fetched for it", async () => {
    const previews: string[] = [];
    server.use(http.get(api("/api/link-preview"), ({ request }) => {
      previews.push(new URL(request.url).searchParams.get("url") ?? "");
      return new HttpResponse(null, { status: 404 });
    }));
    const { container } = renderWithAuth(
      <MessageList messages={[msg.user("Use https://cdn.example/a/clip.mp4 and see https://site.example/post")]} />,
    );
    expect(container.querySelector("video")).toHaveAttribute("src", "https://cdn.example/a/clip.mp4#t=0.1");
    await waitFor(() => expect(previews).toEqual(["https://site.example/post"]));
  });

  it("a reply's media ref reads unavailable in a list given no resolver (read-only views)", () => {
    const { container } = renderWithAuth(<MessageList messages={[msg.agent("![clip](1a2b3c4d:1)")]} />);
    expect(container.querySelector("video")).toBeNull();
    expect(screen.getByTestId("inert-chat-media")).toHaveTextContent("clip · Media unavailable");
  });

  it("shows the empty state only when there is nothing at all to render", () => {
    renderWithAuth(<MessageList messages={[]} />);
    expect(screen.getByText("Tell the agent what to post about — or paste a link or text.")).toBeInTheDocument();
  });

  it("hides the empty state as soon as an optimistic message exists", () => {
    renderWithAuth(<MessageList messages={[]} pendingMessage={pendingMsg({ content: "make a post" })} />);

    expect(screen.queryByText("Tell the agent what to post about — or paste a link or text.")).not.toBeInTheDocument();
    expect(screen.getByText("make a post")).toBeInTheDocument();
  });

  it("an image turn's message reads as an image request with its input photos, not as typed words", () => {
    const request: ChatMessage = {
      ...msg.user("Turn this into an evening version"),
      attachments: [{ id: "cp2", n: 2, url: "https://cdn.test/cp2.jpg" }],
      imageRequest: {
        generationId: "g1",
        references: [
          { kind: "chat_photo", id: "cp2", n: 2, url: "https://cdn.test/cp2.jpg" },
          { kind: "post_media", id: "m1", url: "https://cdn.test/m1.jpg" },
        ],
      },
    };
    renderWithAuth(<MessageList messages={[msg.user("plain words"), request]} pendingMessage={pendingMsg({ imageRequest: { generationId: null, references: [] } })} />);
    // The typed message has no label; the request and the pending image turn do.
    expect(screen.getAllByTestId("image-request-label")).toHaveLength(2);
    expect(screen.getByText("Turn this into an evening version")).toBeInTheDocument();
    // Its photos once each: the one added with it, and the post's image it started from.
    expect(screen.getAllByRole("img").map((img) => img.getAttribute("src"))).toEqual([
      "https://cdn.test/cp2.jpg", "https://cdn.test/m1.jpg",
    ]);
  });

  it("renders a user message in an indexed bubble — the id the scroll manager keys on", () => {
    const { container } = renderWithAuth(<MessageList messages={[msg.user("hello world")]} />);

    expect(screen.getByText("hello world")).toBeInTheDocument();
    expect(container.querySelector('[data-message-id="user-0"]')).not.toBeNull();
  });

  it("parses markdown in agent answers so lists and emphasis are not shown as raw asterisks", () => {
    const { container } = renderWithAuth(
      <MessageList messages={[msg.agent("**bold** text\n\n- one\n- two")]} />,
    );

    const prose = container.querySelector(".prose")!;
    expect(within(prose as HTMLElement).getByText("bold").tagName).toBe("STRONG");
    expect(prose.querySelectorAll("ul li")).toHaveLength(2);
  });

  it("opens agent links in a new tab with noopener noreferrer — the tab-nabbing guard", async () => {
    renderWithAuth(<MessageList messages={[msg.agent("see [x](https://e.com)")]} />);

    const link = screen.getByRole("link", { name: "x" });
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow");
    await waitFor(() => expect(link).toBeInTheDocument());
  });

  it("renders a thought as raw pre-wrapped text, never as markdown", () => {
    renderWithAuth(<MessageList messages={[msg.thought("**not bold** reasoning")]} />);

    expect(screen.getByText("Thinking")).toBeInTheDocument();
    const body = screen.getByText("**not bold** reasoning");
    expect(body.querySelector("strong")).toBeNull();
    expect(body.className).toContain("whitespace-pre-wrap");
  });

  it("renders an error message in a destructive bubble with an alert icon", () => {
    const { container } = renderWithAuth(<MessageList messages={[msg.error("boom")]} />);

    const bubble = container.querySelector('[data-message-id="error-0"]')!;
    expect(within(bubble as HTMLElement).getByText("boom")).toBeInTheDocument();
    expect(bubble.querySelector("svg")).not.toBeNull();
    expect(bubble.innerHTML).toContain("destructive");
  });

  it("drops an unknown message type without losing its neighbours", () => {
    const weird = { type: "weird", content: "???", timestamp: TS } as unknown as ChatMessage;
    renderWithAuth(<MessageList messages={[msg.user("before"), weird, msg.agent("after")]} />);

    expect(screen.getByText("before")).toBeInTheDocument();
    expect(screen.getByText("after")).toBeInTheDocument();
    expect(screen.queryByText("???")).not.toBeInTheDocument();
  });

  it("renders the processing indicator, last, only while a run is live", () => {
    // jsdom's nwsapi selector engine silently fails to parse an unescaped `[`
    // inside an attribute value (valid CSS in real browsers), so escape it.
    const indicator = '[class*="animate-\\[squish"]';
    const { container, rerender } = renderWithAuth(
      <MessageList messages={[msg.agent("done")]} />,
    );
    expect(container.querySelector(indicator)).toBeNull();

    rerender(<MessageList messages={[msg.agent("done")]} isProcessing />);

    const dot = container.querySelector(indicator);
    expect(dot).not.toBeNull();
    // It must sit after the last message, or the chat reads as if the answer
    // arrived before the work started.
    const list = container.querySelector("div.flex.flex-col")!;
    expect(list.lastElementChild!.contains(dot)).toBe(true);
  });

  /**
   * A `tool_call` is persisted in the transcript, so on reload the chips are
   * re-rendered with nothing running. A tool that gives a `done` label switches
   * to it once it is not the active chip; one that does not is untouched, which
   * is why the posts chat below still reads the same.
   */
  it("speaks in the past tense about a tool call that is no longer running", () => {
    const { rerender } = renderWithAuth(
      <MessageList messages={[msg.tool("get_postory_help"), msg.tool("create_post")]} />,
    );

    expect(screen.getByText("Checked Postory's help")).toBeInTheDocument();
    expect(screen.queryByText("Checking Postory's help...")).not.toBeInTheDocument();
    expect(screen.getByText("Created the post")).toBeInTheDocument();

    // The last chip of a live run keeps the present tense — and its shimmer.
    rerender(<MessageList messages={[msg.tool("get_postory_help")]} isProcessing />);
    const live = screen.getByText("Checking Postory's help...");
    expect(live.className).toContain("shimmer-text");
  });

  // A stopped turn kept "Thinking..." above "Run
  // cancelled.", and every reloaded finished turn read as still analyzing.
  it("shows a graph step's progress line only while that step is running", () => {
    const { rerender } = renderWithAuth(
      <MessageList
        messages={[msg.user("tea"), msg.tool("intent_router"), msg.tool("post_planner"), msg.agent("Run cancelled.")]}
      />,
    );
    expect(screen.queryByText("Thinking...")).not.toBeInTheDocument();
    expect(screen.queryByText("Planning posts...")).not.toBeInTheDocument();

    rerender(<MessageList messages={[msg.user("tea"), msg.tool("intent_router")]} isProcessing />);
    expect(screen.getByText("Thinking...").className).toContain("shimmer-text");

    // The same chip once the run is over (stopped, reloaded): nothing at all.
    rerender(<MessageList messages={[msg.user("tea"), msg.tool("intent_router")]} />);
    expect(screen.queryByText("Thinking...")).not.toBeInTheDocument();
  });

  // (minor): a finished turn's hidden chips left empty rows in the
  // list's gap, ~150 px between the user's message and "Created!".
  it("renders no row for a chip that shows nothing, and the running chip's row", () => {
    const steps = [msg.user("tea"), msg.tool("intent_router"), msg.tool("post_planner"), msg.tool("extract_link_content")];
    const { container, rerender } = renderWithAuth(<MessageList messages={[...steps, msg.agent("Created!")]} />);
    expect(container.querySelectorAll('[data-message-id^="tool-"]')).toHaveLength(0);

    rerender(<MessageList messages={steps} isProcessing />);
    const rows = container.querySelectorAll('[data-message-id^="tool-"]');
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent("Reading the link...");
  });

  // "Getting your posts..." stayed over a finished turn and after reload.
  it("says a finished posts read is done; the live run shimmers; neither has a dot before its words", () => {
    const { container, rerender } = renderWithAuth(<MessageList messages={[msg.tool("get_my_posts"), msg.agent("Here they are.")]} />);
    expect(screen.getByText("Got your posts")).toBeInTheDocument();
    expect(screen.queryByText("Getting your posts...")).not.toBeInTheDocument();
    expect(container.querySelector(".shimmer-text")).toBeNull();

    rerender(<MessageList messages={[msg.tool("get_my_posts")]} isProcessing />);
    expect(screen.getByText("Getting your posts...")).toBeInTheDocument();
    expect(screen.getByText("Getting your posts...").className).toContain("shimmer-text");
    expect(screen.getByText("Getting your posts...").previousElementSibling).toBeNull();
  });

  it("says a failed tool call failed whatever its code, never checked", () => {
    renderWithAuth(
      <MessageList
        messages={[{ ...msg.tool("get_postory_help"), toolFailed: true, toolError: "any_other_code" }]}
      />,
    );
    expect(screen.getByText("Couldn't check Postory's help")).toBeInTheDocument();
    expect(screen.queryByText("Checked Postory's help")).not.toBeInTheDocument();
  });

  it("says the turn's web search failed when none of its searches ran", () => {
    const failed = { ...msg.tool("web_search"), toolFailed: true };
    const { rerender } = renderWithAuth(<MessageList messages={[msg.user("q"), failed, msg.agent("No."), msg.user("q2"), msg.tool("web_search")]} />);
    expect(screen.getByText("Couldn't search the web")).toBeInTheDocument();
    rerender(<MessageList messages={[msg.user("q"), failed, msg.tool("web_search"), msg.agent("Found.")]} />);
    expect(screen.getByText("Searched the web")).toBeInTheDocument();
  });
});

describe("MessageList — answer sources", () => {
  it("shows the sources pill when an answer cites sources", () => {
    renderWithAuth(
      <MessageList messages={[msg.agent("grounded", { kbSources: [kbSource(), kbSource()] })]} />,
    );

    expect(screen.getByRole("button", { name: /2 sources$/ })).toBeInTheDocument();
  });

  it("shows no pill for an empty kbSources array — an ungrounded answer must look ungrounded", () => {
    renderWithAuth(<MessageList messages={[msg.agent("plain", { kbSources: [] })]} />);

    expect(screen.queryByRole("button", { name: /source/ })).not.toBeInTheDocument();
  });
});

describe("MessageList — a queued turn", () => {
  // A turn still in the queue read "Planning posts…".
  it("says it waits for a free slot, and marks no step as running", () => {
    renderWithAuth(
      <MessageList messages={[msg.user("a"), { type: "tool_call", content: "post_planner", toolName: "post_planner", timestamp: "t" } as ChatMessage]} isProcessing isQueued />,
    );
    expect(screen.getByTestId("processing-queued")).toHaveTextContent("Waiting for a free slot…");
  });

  it("running, the words stay for a screen reader only", () => {
    renderWithAuth(<MessageList messages={[msg.user("a")]} isProcessing />);
    expect(screen.queryByTestId("processing-queued")).toBeNull();
  });
});

describe("MessageList — a long user message", () => {
  it("reads collapsed with Show more, and opens whole (a 20k-char paste)", async () => {
    const user = userEvent.setup();
    renderWithAuth(<MessageList messages={[msg.user("word ".repeat(4000))]} />);
    const text = screen.getByTestId("user-message-text");
    expect(text.className).toContain("line-clamp");
    await user.click(screen.getByRole("button", { name: "Show more" }));
    expect(screen.getByTestId("user-message-text").className).not.toContain("line-clamp");
    expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
  });

  it("a short one has no toggle", () => {
    renderWithAuth(<MessageList messages={[msg.user("short")]} />);
    expect(screen.queryByTestId("user-message-toggle")).toBeNull();
  });
});

describe("MessageList — the pending bubble", () => {
  it("renders the upgrade notice, not the red failure, when the send hit a plan limit", () => {
    renderWithAuth(
      <MessageList
        messages={[]}
        pendingMessage={pendingMsg({
          limit: { code: "credit_limit", metric: "credits", upgrade_message: "Out of credits." },
        })}
      />,
    );

    expect(screen.getByText("Out of credits.")).toBeInTheDocument();
    expect(screen.queryByText("Not sent.")).not.toBeInTheDocument();
  });

  it("offers Retry on a generic failure and calls back exactly once per click", async () => {
    const onRetry = vi.fn();
    const user = userEvent.setup();
    renderWithAuth(
      <MessageList messages={[]} pendingMessage={pendingMsg({ failed: true })} onRetry={onRetry} />,
    );

    expect(screen.getByText("Not sent.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  // Edit takes the failed message back into the composer (the host moves it).
  it("offers Edit beside Try again on a failed message", async () => {
    const onEditFailed = vi.fn();
    const user = userEvent.setup();
    renderWithAuth(
      <MessageList messages={[]} pendingMessage={pendingMsg({ failed: true })} onRetry={vi.fn()} onEditFailed={onEditFailed} />,
    );
    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect(onEditFailed).toHaveBeenCalledTimes(1);
  });

  it("shows the failure without a Retry button when the host offers no retry", () => {
    renderWithAuth(<MessageList messages={[]} pendingMessage={pendingMsg({ failed: true })} />);

    expect(screen.getByText("Not sent.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  it("prefers the limit notice when a message is both limited and failed", () => {
    renderWithAuth(
      <MessageList
        messages={[]}
        pendingMessage={pendingMsg({
          failed: true,
          limit: { code: "credit_limit", upgrade_message: "Out of credits." },
        })}
      />,
    );

    expect(screen.getByText("Out of credits.")).toBeInTheDocument();
    expect(screen.queryByText("Not sent.")).not.toBeInTheDocument();
  });

  it("copies the message text to the clipboard from the bubble's copy button", async () => {
    // fireEvent, not userEvent: `userEvent.setup()` installs its OWN
    // navigator.clipboard stub and would swallow the call we are asserting on.
    const clipboard = stubClipboard();
    renderWithAuth(<MessageList messages={[msg.user("copy me")]} />);

    fireEvent.click(screen.getByRole("button", { name: "Copy text" }));

    expect(clipboard.writeText).toHaveBeenCalledWith("copy me");
    await waitFor(() => expect(screen.getByRole("button", { name: "Copy text" })).toBeInTheDocument());
  });
});

describe("MessageList — tip placement", () => {
  // A real tip: the bubble renders through react-intl, and the test IntlProvider
  // throws on an id that en.json does not define.
  const tip: TipDefinition = TIPS.find((t) => t.id === 1)!;
  // en.json's "chat_tips.connect_account.text": "Connect your {networks} channel …",
  // {networks} the user's catalog's networks, so the list itself is not pinned here.
  const TIP_TEXT = /Connect your .+ channel to publish and schedule the posts you create in Studio\./;

  it("inserts the tip before the first agent bubble at or after the insertion index", () => {
    tipEngine.activeTip = tip;
    tipEngine.tipInsertIndex = 2;

    const { container } = renderWithAuth(
      <MessageList
        messages={[msg.user("a"), msg.agent("first"), msg.user("b"), msg.agent("second")]}
      />,
    );

    const ids = [...container.querySelectorAll("[data-message-id]")].map((n) =>
      n.getAttribute("data-message-id"),
    );
    expect(ids).toEqual(["user-0", "agent-1", "user-2", "tip", "agent-3"]);
    expect(screen.getAllByText(TIP_TEXT)).toHaveLength(1);
  });

  it("is never put before a message no turn wrote (an image drawn outside one)", () => {
    tipEngine.activeTip = tip;
    tipEngine.tipInsertIndex = 1;
    const { container } = renderWithAuth(
      <MessageList messages={[msg.user("a"), { ...msg.agent("New image on post 1."), id: "image:g1" }, msg.user("b"), msg.agent("reply")]} />,
    );
    const ids = [...container.querySelectorAll("[data-message-id]")].map((n) => n.getAttribute("data-message-id"));
    expect(ids).toEqual(["user-0", "agent-1", "user-2", "tip", "agent-3"]);
  });

  it("falls back to the end of the list — exactly once — when no later agent message exists", () => {
    tipEngine.activeTip = tip;
    tipEngine.tipInsertIndex = 5;

    const { container } = renderWithAuth(
      <MessageList messages={[msg.user("a"), msg.agent("only")]} />,
    );

    const ids = [...container.querySelectorAll("[data-message-id]")].map((n) =>
      n.getAttribute("data-message-id"),
    );
    expect(ids).toEqual(["user-0", "agent-1", "tip"]);
    expect(screen.getAllByText(TIP_TEXT)).toHaveLength(1);
  });

  // "Connect an AI agent" under the out-of-credits card; a tip above a refusal.
  it("shows no tip beside a limit, an error or a reply whose action failed", () => {
    tipEngine.activeTip = tip;
    tipEngine.tipInsertIndex = 5;
    const failure = { kind: "failure", action: "publish_now", code: "preflight_failed" } as NonNullable<ChatMessage["cards"]>[number];
    const { unmount } = renderWithAuth(
      <MessageList
        messages={[msg.user("a"), msg.agent("only")]}
        pendingMessage={pendingMsg({ limit: { code: "credit_limit", upgrade_message: "Out of credits." } })}
      />,
    );
    expect(screen.queryByText(TIP_TEXT)).toBeNull();
    unmount();
    const second = renderWithAuth(<MessageList messages={[msg.user("a"), msg.agent("x"), msg.error("boom")]} />);
    expect(screen.queryByText(TIP_TEXT)).toBeNull();
    second.unmount();
    tipEngine.tipInsertIndex = 1;
    renderWithAuth(<MessageList messages={[msg.user("a"), msg.agent("refused", { cards: [failure] })]} />);
    expect(screen.queryByText(TIP_TEXT)).toBeNull();
  });

  it("renders the tip from the catalogue, its link in a new tab, and dismisses on click", async () => {
    tipEngine.activeTip = tip;
    tipEngine.tipInsertIndex = 0;
    const user = userEvent.setup();

    renderWithAuth(<MessageList messages={[msg.agent("hi")]} />);

    expect(screen.getByText("TIP:")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /Connect now/ });
    expect(link).toHaveAttribute("href", "/settings/channels");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");

    await user.click(screen.getByRole("button", { name: "Dismiss tip" }));
    expect(tipEngine.dismissTip).toHaveBeenCalledTimes(1);
  });
});
