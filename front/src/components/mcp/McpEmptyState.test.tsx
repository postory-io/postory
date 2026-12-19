import { describe, expect, it, vi } from "vitest";
import { act, renderWithProviders, screen, waitFor } from "@/test/render";
import { controllableIntersectionObserver } from "@/test/fakes/browser";
import { McpEmptyState } from "./McpEmptyState";
import { CONNECT_TAB_HREF } from "./guide";

// A plain function, not a spy: a spy keeps the failure case's rejected promise
// in its results and the run reports it as unhandled though the screen catches it.
const api = vi.hoisted(() => ({ calls: 0, answer: (): Promise<unknown> => Promise.resolve(null) }));
vi.mock("@/services/apiKeys", () => ({ listApiKeys: () => { api.calls += 1; return api.answer(); } }));

function keys(count: number) {
  return { keys: Array.from({ length: count }, (_, n) => ({ id: `k${n}` })), available_scopes: [], max_keys: 5, server_url: "" };
}

describe("McpEmptyState — a user whose only connection is a key", () => {
  it("points to their key on the API keys tab", async () => {
    api.answer = () => Promise.resolve(keys(1));
    renderWithProviders(<McpEmptyState />);
    expect(await screen.findByTestId("mcp-empty-keys")).toHaveTextContent("Your API key is in Settings → API keys.");
    expect(screen.getByRole("link", { name: "Open API keys" })).toHaveAttribute("href", "/settings/api-keys");
    expect(screen.getByText("Manage your social with AI")).toBeInTheDocument();
  });

  it("counts several keys", async () => {
    api.answer = () => Promise.resolve(keys(3));
    renderWithProviders(<McpEmptyState />);
    expect(await screen.findByTestId("mcp-empty-keys")).toHaveTextContent("Your 3 API keys are in Settings → API keys.");
  });

  it("says nothing of keys to a user with none", async () => {
    api.answer = () => Promise.resolve(keys(0));
    const before = api.calls;
    renderWithProviders(<McpEmptyState />);
    await waitFor(() => expect(api.calls).toBe(before + 1));
    await Promise.resolve();
    expect(screen.queryByTestId("mcp-empty-keys")).toBeNull();
  });

  it("hides the line when the key list cannot be read", async () => {
    api.answer = () => Promise.reject(new Error("down"));
    renderWithProviders(<McpEmptyState />);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByTestId("mcp-empty-keys")).toBeNull();
  });
});

describe("McpEmptyState — the Claude loop", () => {
  it("shows the home page's Claude loop, labelled, with its caption", async () => {
    api.answer = () => Promise.resolve(keys(0));
    const observer = controllableIntersectionObserver();
    // A poster alone: jsdom plays no video, and the still is what reduced motion shows.
    renderWithProviders(<McpEmptyState introLoop={{ poster: "/videos/home/claude.webp?v=1" }} />);
    // Lazy: nothing is fetched until the frame comes near the viewport.
    expect(screen.queryByRole("img", { name: /Claude writing/ })).toBeNull();
    act(() => observer.trigger(true));
    const still = await screen.findByRole("img", { name: "Claude writing a week of posts and saving them as Postory drafts" });
    expect(still).toHaveAttribute("src", "/videos/home/claude.webp?v=1");
    expect(still.closest(".hm-frame")).toHaveStyle({ aspectRatio: "16/10" });
    expect(screen.getByText("Claude writes a week of posts and saves them as Postory drafts.")).toBeInTheDocument();
  });
});

describe("McpEmptyState — how to start", () => {
  it("ends on the header's own \"Connect an agent\" control, linking to the Connect tab, with no \"try asking\" box", async () => {
    api.answer = () => Promise.resolve(keys(0));
    renderWithProviders(<McpEmptyState />);
    const connect = screen.getByTestId("mcp-empty-connect");
    expect(connect).toHaveTextContent("Connect an agent");
    expect(connect).toHaveAttribute("href", CONNECT_TAB_HREF);
    expect(connect).toHaveAttribute("data-variant", "accent");
    expect(screen.queryByText(/try asking/i)).toBeNull();
    expect(screen.queryByText("How to connect")).toBeNull();
    await waitFor(() => expect(api.calls).toBeGreaterThan(0));
  });
});
