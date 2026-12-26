import { beforeEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import { http, HttpResponse } from "msw";
import { AuthContext } from "@/contexts/AuthContext";
import { LOCAL_AI_PROVIDERS, makeLocalAiUser } from "@/test/factories/user";
import type { LocalAiProvider } from "@/types/auth";
import { makeAuthValue, renderWith } from "@/test/render/providers";
import { screen, userEvent, waitFor } from "@/test/render";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { api } from "@/test/msw/base";
import { closeSubscriptionLogin, useSubscriptionLoginTarget } from "@/lib/subscriptionLogin";
import { LocalAiSettings } from "./LocalAiSettings";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
let stored: Record<string, boolean> = { claude: false, codex: false };
let accounts: { key: string; name: string; state: string; email?: string; plan?: string; resets_at?: string }[] = [];
function Settings({ providers = LOCAL_AI_PROVIDERS }: { providers?: LocalAiProvider[] }) {
  const [user, setUser] = useState(makeLocalAiUser(stored, { local_ai_providers: providers }));
  return <AuthContext.Provider value={makeAuthValue({ user, refreshUser: async () => {
    setUser({ ...user, local_subscriptions: { ...stored } });
  } })}><LocalAiSettings /></AuthContext.Provider>;
}
beforeEach(() => {
  stored = { claude: false, codex: false };
  accounts = [];
  closeSubscriptionLogin();
  server.use(http.get(api("/api/local-ai/subscriptions"), () => HttpResponse.json({ accounts })));
  server.use(http.put(api("/api/creator-settings"), async ({ request }) => {
    const body = await request.json() as { agent_preferences: { local_subscriptions: Record<string, boolean> } };
    stored = { ...stored, ...body.agent_preferences.local_subscriptions };
    return HttpResponse.json({ agent_preferences: { local_subscriptions: stored } });
  }));
});
describe("local subscription opt-in", () => {
  it("starts off, persists only the changed preference and refreshes the user's projection", async () => {
    const requests = captureRequests();
    renderWith(<Settings />);
    const claude = screen.getByRole("switch", { name: "Claude" });
    const codex = screen.getByRole("switch", { name: "Codex" });
    expect(claude).not.toBeChecked();
    expect(codex).not.toBeChecked();
    await userEvent.click(claude);
    await waitFor(() => expect(claude).toBeChecked());
    await userEvent.click(codex);
    await waitFor(() => expect(codex).toBeChecked());
    expect(claude).toBeChecked();
    await userEvent.click(claude);
    await waitFor(() => expect(claude).not.toBeChecked());
    expect(codex).toBeChecked();
    expect((await requests.matching("/api/creator-settings")).map(r => r.jsonBody)).toEqual([
      { agent_preferences: { local_subscriptions: { claude: true } } },
      { agent_preferences: { local_subscriptions: { codex: true } } },
      { agent_preferences: { local_subscriptions: { claude: false } } },
    ]);
  });
  it("keeps a failed save off and re-enables its switches", async () => {
    server.use(http.put(api("/api/creator-settings"), () => HttpResponse.json({ detail: "Unavailable" }, { status: 503 })));
    renderWith(<Settings />);
    const claude = screen.getByRole("switch", { name: "Claude" });
    await userEvent.click(claude);
    const { toast } = await import("sonner");
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(claude).toBeEnabled();
    expect(claude).not.toBeChecked();
  });
  it("shows a toggle for every provider the server lists, with no code for it", async () => {
    const requests = captureRequests();
    renderWith(<Settings providers={[...LOCAL_AI_PROVIDERS, { key: "grok", name: "Grok", capabilities: ["chat", "image", "video"], description: "Grok Imagine pictures and video." }]} />);
    expect(screen.getAllByRole("switch").map((s) => s.getAttribute("aria-label"))).toEqual([
      "Claude", "Codex", "Grok",
    ]);
    expect(screen.getByRole("switch", { name: "Grok" })).toHaveAccessibleDescription(/^Chat, post writing, Grok Imagine pictures and video/);
    const grok = screen.getByRole("switch", { name: "Grok" });
    await userEvent.click(grok);
    await waitFor(() => expect(grok).toBeChecked());
    expect((await requests.matching("/api/creator-settings")).map(r => r.jsonBody)).toEqual([
      { agent_preferences: { local_subscriptions: { grok: true } } },
    ]);
  });
  it("asks nothing about accounts while no subscription is on", () => {
    const requests = captureRequests();
    renderWith(<Settings />);
    expect(screen.getAllByRole("switch")).toHaveLength(2);
    return requests.count("/api/local-ai").then((count) => expect(count).toBe(0));
  });
  it("says whose account each enabled one is and opens its sign-in", async () => {
    stored = { claude: true, codex: true };
    accounts = [
      { key: "claude", name: "Claude", state: "limited", email: "me@example.test", plan: "max" },
      { key: "codex", name: "Codex", state: "logged_out" },
    ];
    function Target() { return <output>{useSubscriptionLoginTarget() ?? "none"}</output>; }
    renderWith(<><Settings /><Target /></>);
    expect(await screen.findByText(/me@example\.test · Max plan/)).toBeInTheDocument();
    expect(screen.getByText("Usage limit reached. Try again later.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reconnect account: Claude" }));
    expect(screen.getByRole("status")).toHaveTextContent("claude");
    await userEvent.click(screen.getByRole("button", { name: "Connect account: Codex" }));
    expect(screen.getByRole("status")).toHaveTextContent("codex");
  });
  it("logs a connected one out only after a yes, then reads its account again", async () => {
    stored = { claude: true, codex: false };
    accounts = [{ key: "claude", name: "Claude", state: "ready", email: "me@example.test" }];
    server.use(http.post(api("/api/local-ai/subscriptions/claude/logout"), () => {
      accounts = [{ key: "claude", name: "Claude", state: "logged_out" }];
      return HttpResponse.json({ state: "idle", needs_code: false });
    }));
    const requests = captureRequests();
    renderWith(<Settings />);
    await userEvent.click(await screen.findByRole("button", { name: "Log out: Claude" }));
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await requests.count("/logout")).toBe(0);
    await userEvent.click(screen.getByRole("button", { name: "Log out: Claude" }));
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(await screen.findByRole("button", { name: "Connect account: Claude" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Log out: Claude" })).not.toBeInTheDocument();
    expect(await requests.count("/logout")).toBe(1);
  });
  it("says so when a logout did not happen", async () => {
    stored = { claude: true, codex: false };
    accounts = [{ key: "claude", name: "Claude", state: "ready" }];
    server.use(http.post(api("/api/local-ai/subscriptions/claude/logout"), () => HttpResponse.json({ state: "failed", reason: "failed", needs_code: false })));
    renderWith(<Settings />);
    await userEvent.click(await screen.findByRole("button", { name: "Log out: Claude" }));
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));
    const { toast } = await import("sonner");
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't log out. Try again."));
    expect(screen.getByRole("button", { name: "Log out: Claude" })).toBeEnabled();
  });
  it("shows the start command while the local AI service isn't running", async () => {
    stored = { claude: true, codex: false };
    accounts = [{ key: "claude", name: "Claude", state: "unavailable" }];
    renderWith(<Settings />);
    expect(await screen.findByRole("button", { name: "Copy command" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Connect account|Reconnect account|Log out/ })).not.toBeInTheDocument();
  });
  it("lists no toggle when the server offers no provider", () => {
    renderWith(<Settings providers={[]} />);
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
  });
});
