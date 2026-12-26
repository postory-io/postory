/** The app's sign-in to a local subscription: the link and code flows, and closing before the end. */
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { act, screen, userEvent, waitFor } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { closeSubscriptionLogin } from "@/lib/subscriptionLogin";

import { SubscriptionLoginDialog } from "./SubscriptionLoginDialog";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const waiting = { state: "waiting", url: "https://claude.ai/oauth/authorize?x=1", code: null, needs_code: true, reason: null };
const done = { state: "done", url: null, code: null, needs_code: false, reason: null };
const login = (p: string) => api(`/api/local-ai/subscriptions/${p}/login`);
let view: Record<string, unknown>;

beforeEach(() => {
  closeSubscriptionLogin();
  view = waiting;
  server.use(
    http.get(api("/api/local-ai/subscriptions"), () => HttpResponse.json({ accounts: [{ key: "claude", name: "Claude", state: "ready", email: "new@example.test" }] })),
    http.post(login("claude"), () => HttpResponse.json(view)),
    http.get(login("claude"), () => HttpResponse.json(view)),
    http.delete(login("claude"), () => HttpResponse.json({ ...done, state: "idle" })),
    http.post(api("/api/local-ai/subscriptions/claude/login/code"), () => {
      view = done;
      return HttpResponse.json({ ...waiting, needs_code: false });
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
});

describe("subscription sign-in", () => {
  it("opens the provider's page, takes the code it gives and says who is logged in", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const requests = captureRequests();
    renderWith(<SubscriptionLoginDialog provider="claude" onClose={vi.fn()} />);
    expect(await screen.findByRole("link", { name: "Open sign-in page" })).toHaveAttribute("href", waiting.url);
    await user.type(screen.getByRole("textbox"), " abcd-1234 #state ");
    await user.click(screen.getByRole("button", { name: "Finish" }));
    // The next read of the sign-in is a poll away.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(await screen.findByText("Logged in as new@example.test.")).toBeInTheDocument();
    expect((await requests.matching("/login/code")).map((r) => r.jsonBody)).toEqual([{ code: "abcd-1234#state" }]);
  });

  it("shows the one-time code of a device sign-in, and closing cancels it", async () => {
    view = { ...waiting, url: "https://auth.openai.com/codex/device", code: "ABCD-12345", needs_code: false };
    const requests = captureRequests();
    const onClose = vi.fn();
    renderWith(<SubscriptionLoginDialog provider="claude" onClose={onClose} />);
    expect(await screen.findByTestId("subscription-login-code")).toHaveTextContent("ABCD-12345");
    expect(screen.getByRole("link", { name: "Copy code and open sign-in page" })).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalled();
    await waitFor(async () => expect((await requests.matching("/claude/login")).map((r) => r.method)).toContain("DELETE"));
  });

  it("mounted again for the same opening, reads the sign-in under way instead of starting another", async () => {
    const requests = captureRequests();
    const first = renderWith(<SubscriptionLoginDialog provider="claude" onClose={vi.fn()} />);
    await screen.findByRole("link", { name: "Open sign-in page" });
    first.unmount();
    renderWith(<SubscriptionLoginDialog provider="claude" onClose={vi.fn()} />);
    await screen.findByRole("link", { name: "Open sign-in page" });
    expect((await requests.matching("/claude/login")).filter((r) => r.method === "POST")).toHaveLength(1);
  });

  it("keeps the window it was opened over from taking focus, and gives it back", async () => {
    const under = document.body.appendChild(Object.assign(document.createElement("div"), { inert: false }));
    under.setAttribute("role", "dialog");
    const shown = renderWith(<SubscriptionLoginDialog provider="claude" onClose={vi.fn()} />);
    await screen.findByRole("link", { name: "Open sign-in page" });
    expect(under.inert).toBe(true);
    shown.unmount();
    expect(under.inert).toBe(false);
    under.remove();
  });

  it("says why it failed and starts again", async () => {
    view = { ...done, state: "failed", reason: "unavailable" };
    renderWith(<SubscriptionLoginDialog provider="claude" onClose={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Local AI isn't running.");
    expect(screen.getByRole("button", { name: "Copy command" })).toBeInTheDocument();
    view = waiting;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: "Open sign-in page" })).toBeInTheDocument();
  });
});
