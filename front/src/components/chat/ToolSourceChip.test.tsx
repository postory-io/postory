/**
 * A tool chip opens to what its call brought into the turn: closed by default, read
 * once on the first open, pulled text rendered as data (markdown through the agent answer's map, no raw
 * HTML), and only where the chat's owner can read it.
 */
import { describe, expect, it, vi } from "vitest";

import { renderWithAuth } from "@/test/render/auth";
import { screen, userEvent, waitFor } from "@/test/render";
import { makeUser } from "@/test/factories/user";
import { backendIso } from "@/test/support/time";
import type { ToolSource } from "@/services/sessionToolSources";
import type { ChatMessage } from "@/types/session";

import { MessageList } from "./MessageList";

const TS = backendIso();
const chip = (toolName: string, sourceCallId?: string): ChatMessage => ({
  type: "tool_call", content: toolName, toolName, timestamp: TS, ...(sourceCallId ? { sourceCallId } : {}),
});
const view = (over: Partial<ToolSource>): ToolSource => ({
  kind: "connector", tool: "notion__notion-fetch", text: "", markdown: false, truncated: false, shown_bytes: 0,
  sources: [], ...over,
});
const toggle = (name: RegExp | string = "Show what the agent read") => screen.getByRole("button", { name });

describe("a tool chip with a call of its own", () => {
  it("is closed until opened, reads its call once, and shows a connector's answer as fields", async () => {
    const page = { title: "Postory connector test", text: "## Why short posts win\nThey get read." };
    const load = vi.fn<(callId: string) => Promise<ToolSource>>(async () => view({ text: JSON.stringify(page), args: '{\n  "id": "p1"\n}', status: "ok" }));
    renderWithAuth(<MessageList messages={[chip("notion__notion-fetch", "c1")]} onLoadToolSource={load} />);
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText(/Why short posts win/)).not.toBeInTheDocument();

    await userEvent.click(toggle());
    expect(await screen.findByText(/Why short posts win/)).toHaveTextContent(/^## Why short posts win They get read\.$/);
    expect(load).toHaveBeenCalledWith("c1");
    expect(screen.getByText("Sent")).toBeInTheDocument();
    expect(screen.getByText(/"id": "p1"/)).toBeInTheDocument();

    await userEvent.click(toggle("Hide what the agent read"));
    expect(screen.queryByText(/Why short posts win/)).not.toBeInTheDocument();
    await userEvent.click(toggle());
    expect(await screen.findByText(/Why short posts win/)).toBeInTheDocument();
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("shows a search's summary with its numbered sources, and says when the text was cut", async () => {
    const load = vi.fn(async () => view({
      kind: "web_search", tool: "web_search", title: "coffee trends", markdown: true, truncated: true, shown_bytes: 20480,
      text: "Cold brew grows [1].", sources: [{ url: "https://a.example/1", title: "One" }],
    }));
    renderWithAuth(<MessageList messages={[chip("web_search", "s1")]} onLoadToolSource={load} />);
    await userEvent.click(toggle());
    expect(await screen.findByRole("link", { name: "[1]" })).toHaveAttribute("href", "https://a.example/1");
    expect(screen.getByRole("link", { name: "One" })).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(screen.getByText("Showing the first 20 KB")).toBeInTheDocument();
  });

  it("renders a page's markdown as data: no raw HTML element reaches the chat", async () => {
    const hostile = "# Title\n\n<img src=x onerror=alert(1)><script>alert(2)</script>\n\nBody text";
    const load = vi.fn(async () => view({ kind: "link", tool: "read_link", url: "https://news.example/a", markdown: true, text: hostile }));
    const { container } = renderWithAuth(<MessageList messages={[chip("read_link", "l1")]} onLoadToolSource={load} />);
    await userEvent.click(toggle());
    expect(await screen.findByRole("heading", { name: "Title" })).toBeInTheDocument();
    expect(container.querySelector("script, img[src='x']")).toBeNull();
    expect(screen.getByRole("link", { name: "https://news.example/a" })).toHaveAttribute("target", "_blank");
  });

  it("shows a write that waits on the user: its arguments and state, nothing it never returned", async () => {
    const load = vi.fn(async () => view({ tool: "notion__notion-create-pages", status: "needs_approval", args: '{"title": "Plan"}' }));
    renderWithAuth(<MessageList messages={[chip("notion__notion-create-pages", "w1")]} onLoadToolSource={load} />);
    await userEvent.click(toggle());
    expect(await screen.findByText("Waiting for your approval")).toBeInTheDocument();
    expect(screen.getByText('{"title": "Plan"}')).toBeInTheDocument();
    expect(screen.queryByText("Nothing came back.")).not.toBeInTheDocument();
  });

  it("says plainly when a write's record is gone (its connector disconnected), never that it waits", async () => {
    const load = vi.fn(async () => view({ tool: "custom1a2b3c__ask_question", status: "unavailable", args: '{"q": "x"}' }));
    renderWithAuth(<MessageList messages={[chip("custom1a2b3c__ask_question", "w2")]} onLoadToolSource={load} />);
    await userEvent.click(toggle());
    expect(await screen.findByText("No longer available")).toBeInTheDocument();
    expect(screen.queryByText("Waiting for your approval")).not.toBeInTheDocument();
  });

  it("says when it could not load, and loads on Try again", async () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const load = vi.fn<(callId: string) => Promise<ToolSource>>()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(view({ text: "plain answer" }));
    renderWithAuth(<MessageList messages={[chip("notion__notion-search", "c2")]} onLoadToolSource={load} />);
    await userEvent.click(toggle());
    expect(await screen.findByText("Couldn't load this.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("plain answer")).toBeInTheDocument();
    expect(error).toHaveBeenCalledTimes(1);
    error.mockRestore();
  });

  it("names a custom connector by its saved connection name", () => {
    renderWithAuth(<MessageList messages={[{ ...chip("customd8ba4d__ask_question", "d1"), connectorName: "DeepWiki" }]} onLoadToolSource={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Show what the agent read" })).toHaveTextContent(/^Used DeepWiki$/);
    expect(screen.queryByTestId("tool-connector-logo")).not.toBeInTheDocument();
  });

  it("is a plain step where the chat is not the viewer's own (no loader)", () => {
    renderWithAuth(<MessageList messages={[chip("notion__notion-fetch", "c1")]} />);
    expect(screen.getByText("Used Notion")).toBeInTheDocument();
    expect(screen.getByTestId("tool-connector-logo").querySelector("img")).toHaveAttribute("src", "/tool-connectors/notion.svg");
    expect(screen.queryByRole("button", { name: "Show what the agent read" })).not.toBeInTheDocument();
  });

  it("gives each search of the chat its own chip, and the chat's last search no extra one", async () => {
    const load = vi.fn(async (callId: string) => view({ kind: "web_search", tool: "web_search", markdown: true, text: `result ${callId}` }));
    renderWithAuth(
      <MessageList messages={[chip("web_search", "s1"), chip("web_search", "s2")]} onLoadToolSource={load} webSearchResult="session search" />,
    );
    const toggles = screen.getAllByRole("button", { name: "Show what the agent read" });
    expect(toggles).toHaveLength(2);
    await userEvent.click(toggles[1]);
    expect(await screen.findByText("result s2")).toBeInTheDocument();
    expect(screen.queryByText("session search")).not.toBeInTheDocument();
  });
});

describe("the older graph's link marker", () => {
  it("opens to the chat's read page for its owner", async () => {
    const marker = chip("extract_link_content");
    const done = { type: "agent", content: "Here is a post.", timestamp: TS } as ChatMessage;
    renderWithAuth(<MessageList messages={[marker, done]} parsedContent="The article's text" onLoadToolSource={vi.fn()} />);
    await userEvent.click(toggle());
    expect(await screen.findByText("The article's text")).toBeInTheDocument();
  });

});

describe("a chip whose connector draws a card of its own", () => {
  const media = { ...chip("socialscraper__get_media", "m1"), hasWidget: true };
  const load = vi.fn(async () => ({ html: "<html></html>", data: {} }));
  const props = { onLoadToolSource: vi.fn(), onLoadToolWidget: load };

  it("shows it under the chip, unless the video it plays was saved to Media in the same turn", async () => {
    const saved: ChatMessage = {
      type: "agent", content: "Saved.", timestamp: TS,
      cards: [{ kind: "media_saved", savedFiles: [{ assetId: "a1", name: "clip.mp4", mediaType: "video" }] } as NonNullable<ChatMessage["cards"]>[number]],
    };
    const { rerender } = renderWithAuth(<MessageList messages={[media]} {...props} />);
    expect(await screen.findByTestId("connector-widget")).toBeInTheDocument();
    rerender(<MessageList messages={[media, saved]} {...props} />);
    expect(screen.queryByTestId("connector-widget")).not.toBeInTheDocument();
    rerender(<MessageList messages={[media, { type: "user", content: "another", timestamp: TS }, saved]} {...props} />);
    expect(await screen.findByTestId("connector-widget")).toBeInTheDocument();
  });
});
