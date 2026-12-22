import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import BrowserHandoffPage from "./page";
import { stubClipboard, stubLocation } from "@/test/fakes/browser";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render";

const ready = vi.hoisted(() => ({ capture: vi.fn() }));
vi.mock("@/lib/analyticsReady", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/analyticsReady")>();
  return { ...actual, captureWhenReady: ready.capture };
});

const auth = vi.hoisted(() => ({ user: null as { email: string } | null, isLoading: false }));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => auth }));
beforeEach(() => {
  auth.user = null;
  auth.isLoading = false;
  localStorage.clear();
  sessionStorage.clear();
});

const TICKET = "one-time-ticket-value-1234567890";
const GSA_IOS =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) GSA/444.0.0 Mobile/15E148 Safari/604.1";
const SAFARI_IOS =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1";

function useUserAgent(ua: string) {
  vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(ua);
}

function exchangeServer(destination = "/welcome?connect=threads") {
  const tickets: unknown[] = [];
  server.use(
    http.post(api("/api/auth/browser-handoff/exchange"), async ({ request }) => {
      tickets.push(await request.json());
      expect(request.headers.get("authorization")).toBeNull();
      return HttpResponse.json({
        access_token: "fresh-system-browser-token",
        token_type: "bearer",
        destination,
      });
    }),
  );
  return tickets;
}

/** No captured event may carry the one-time ticket, in any property. */
function expectNoTicketInEvents() {
  expect(ready.capture).toHaveBeenCalled();
  for (const call of ready.capture.mock.calls) {
    expect(JSON.stringify(call)).not.toContain(TICKET);
  }
}

describe("browser handoff page", () => {
  it("exchanges the fragment ticket, stores the session, and resumes connection", async () => {
    useUserAgent(SAFARI_IOS);
    const location = stubLocation(`http://localhost:3000/browser-handoff#token=${TICKET}`);
    const tickets = exchangeServer();

    renderWithProviders(<BrowserHandoffPage />);

    await waitFor(() =>
      expect(location.replace).toHaveBeenCalledWith("/welcome?connect=threads"),
    );
    expect(tickets).toEqual([{ ticket: TICKET }]);
    expect(localStorage.getItem("auth_token")).toBe("fresh-system-browser-token");
    expect(screen.queryByTestId("browser-handoff-continue-anyway")).toBeNull();
    expect(ready.capture).not.toHaveBeenCalledWith(
      "oauth_browser_handoff_blocked_in_app",
      expect.anything(),
    );
    expectNoTicketInEvents();
  });

  it.each(["linkedin", "instagram", "facebook", "youtube", "pinterest", "tiktok"])("resumes a %s connection, too", async (platform) => {
    useUserAgent(SAFARI_IOS);
    const location = stubLocation(`http://localhost:3000/browser-handoff#token=${TICKET}`);
    exchangeServer(`/accounts?connect=${platform}`);

    renderWithProviders(<BrowserHandoffPage />);

    await waitFor(() => expect(location.replace).toHaveBeenCalledWith(`/accounts?connect=${platform}`));
  });

  it("inside the Google app on iOS keeps the ticket unspent and points to Safari", async () => {
    useUserAgent(GSA_IOS);
    const location = stubLocation(`http://localhost:3000/browser-handoff#token=${TICKET}`);
    const tickets = exchangeServer();

    renderWithProviders(<BrowserHandoffPage />);

    expect(await screen.findByText("Open this link in Safari")).toBeInTheDocument();
    expect(
      screen.getByText(
        "You're inside the Google app's browser, which won't keep you signed in. Your secure link hasn't been used and still works once you paste it into Safari.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Copy the link, open Safari from your Home Screen, and paste it into the address bar.",
      ),
    ).toBeInTheDocument();
    expect(ready.capture).toHaveBeenCalledExactlyOnceWith("oauth_browser_handoff_blocked_in_app", {
      detected_app: "Google",
      detected_os: "ios",
    });
    // Give a stray exchange every chance to fire before asserting it did not.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(tickets).toEqual([]);
    expect(location.replace).not.toHaveBeenCalled();

    const user = userEvent.setup();
    const { writeText } = stubClipboard();
    await user.click(screen.getByRole("button", { name: "Copy link" }));
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledExactlyOnceWith(
        `http://localhost:3000/browser-handoff#token=${TICKET}`,
      ),
    );
    expect(await screen.findByRole("button", { name: "Link copied" })).toBeInTheDocument();
    expect(tickets).toEqual([]);

    await user.click(screen.getByRole("button", { name: "Continue here anyway" }));

    await waitFor(() =>
      expect(location.replace).toHaveBeenCalledWith("/welcome?connect=threads"),
    );
    expect(tickets).toEqual([{ ticket: TICKET }]);
    expect(ready.capture).toHaveBeenCalledWith("oauth_browser_handoff_continue_anyway", {
      detected_app: "Google",
      detected_os: "ios",
    });
    expect(ready.capture).toHaveBeenCalledWith("oauth_browser_handoff_exchanged", {
      destination: "/welcome?connect=threads",
    });
    expectNoTicketInEvents();
  });

  it("another user's session: says whose link it is and spends nothing until the switch is confirmed", async () => {
    useUserAgent(SAFARI_IOS);
    localStorage.setItem("auth_token", "session-of-b");
    auth.user = { email: "b@example.com" };
    const location = stubLocation(`http://localhost:3000/browser-handoff#token=${TICKET}`);
    const calls: { body: unknown; authorization: string | null }[] = [];
    server.use(
      http.post(api("/api/auth/browser-handoff/exchange"), async ({ request }) => {
        const body = (await request.json()) as { confirm_switch?: boolean };
        calls.push({ body, authorization: request.headers.get("authorization") });
        if (!body.confirm_switch) {
          return HttpResponse.json(
            { detail: "Confirm the switch first.", code: "account_switch_required", email_masked: "a•••@example.com" },
            { status: 409 },
          );
        }
        return HttpResponse.json({ access_token: "session-of-a", token_type: "bearer", destination: "/accounts?connect=youtube" });
      }),
    );

    renderWithProviders(<BrowserHandoffPage />);

    expect(await screen.findByText("Switch accounts?")).toBeInTheDocument();
    expect(
      screen.getByText(
        "This link signs you in as a•••@example.com. You're signed in here as b@example.com. Channels you connect next go to a•••@example.com. If you didn't create this link, stay signed in.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Stay signed in" })).toHaveAttribute("href", "/settings/channels");
    expect(calls).toEqual([{ body: { ticket: TICKET }, authorization: "Bearer session-of-b" }]);
    expect(localStorage.getItem("auth_token")).toBe("session-of-b");
    expect(location.replace).not.toHaveBeenCalled();

    await userEvent.setup().click(screen.getByRole("button", { name: "Switch accounts" }));

    await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/accounts?connect=youtube"));
    expect(calls[1].body).toEqual({ ticket: TICKET, confirm_switch: true });
    expect(localStorage.getItem("auth_token")).toBe("session-of-a");
    expectNoTicketInEvents();
  });

  it("a reload of the confirm card asks again: the unspent link survives in this tab until Cancel", async () => {
    useUserAgent(SAFARI_IOS);
    stubLocation(`http://localhost:3000/browser-handoff#token=${TICKET}`);
    const calls: unknown[] = [];
    server.use(
      http.post(api("/api/auth/browser-handoff/exchange"), async ({ request }) => {
        calls.push(await request.json());
        return HttpResponse.json(
          { detail: "Confirm it first.", code: "account_switch_required", email_masked: "a•••@example.com", destination: "/accounts?connect=x" },
          { status: 409 },
        );
      }),
    );

    const first = renderWithProviders(<BrowserHandoffPage />);
    expect(await screen.findByText("Continue as a•••@example.com?")).toBeInTheDocument();
    first.unmount();

    // The reload: the address bar was scrubbed, so the fragment is gone.
    stubLocation("http://localhost:3000/browser-handoff");
    renderWithProviders(<BrowserHandoffPage />);
    expect(await screen.findByText("Continue as a•••@example.com?")).toBeInTheDocument();
    expect(calls).toEqual([{ ticket: TICKET }, { ticket: TICKET }]);

    await userEvent.setup().click(screen.getByRole("link", { name: "Cancel" }));
    expect(sessionStorage.length).toBe(0);
  });

  it("signed-out browser: names the account and the network, and spends nothing until Continue", async () => {
    useUserAgent(SAFARI_IOS);
    const location = stubLocation(`http://localhost:3000/browser-handoff#token=${TICKET}`);
    const calls: unknown[] = [];
    server.use(
      http.post(api("/api/auth/browser-handoff/exchange"), async ({ request }) => {
        const body = (await request.json()) as { confirm_switch?: boolean };
        calls.push(body);
        if (!body.confirm_switch) {
          return HttpResponse.json(
            {
              detail: "Confirm it first.",
              code: "account_switch_required",
              email_masked: "a•••@example.com",
              destination: "/accounts?connect=x",
            },
            { status: 409 },
          );
        }
        return HttpResponse.json({ access_token: "session-of-a", token_type: "bearer", destination: "/accounts?connect=x" });
      }),
    );

    renderWithProviders(<BrowserHandoffPage />);

    expect(await screen.findByText("Continue as a•••@example.com?")).toBeInTheDocument();
    expect(
      screen.getByText(
        "This link signs you in to Postory as a•••@example.com and connects X to that account. If you didn't create this link yourself, cancel.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Cancel" })).toHaveAttribute("href", "/login");
    expect(screen.queryByRole("button", { name: "Switch accounts" })).toBeNull();
    expect(calls).toEqual([{ ticket: TICKET }]);
    expect(localStorage.getItem("auth_token")).toBeNull();
    expect(location.replace).not.toHaveBeenCalled();

    await userEvent.setup().click(screen.getByRole("button", { name: "Continue and connect X" }));

    await waitFor(() => expect(location.replace).toHaveBeenCalledWith("/accounts?connect=x"));
    expect(calls[1]).toEqual({ ticket: TICKET, confirm_switch: true });
    expect(localStorage.getItem("auth_token")).toBe("session-of-a");
    expectNoTicketInEvents();
  });

  it("waits for the browser's own session before it exchanges the link", async () => {
    useUserAgent(SAFARI_IOS);
    auth.isLoading = true;
    stubLocation(`http://localhost:3000/browser-handoff#token=${TICKET}`);
    const tickets = exchangeServer();

    const { rerender } = renderWithProviders(<BrowserHandoffPage />);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(tickets).toEqual([]);

    auth.isLoading = false;
    rerender(<BrowserHandoffPage />);
    await waitFor(() => expect(tickets).toEqual([{ ticket: TICKET }]));
  });

  it("refuses a query-string credential and offers normal sign-in", async () => {
    useUserAgent(SAFARI_IOS);
    stubLocation("http://localhost:3000/browser-handoff?token=query-ticket-value-1234567890");
    const tickets = exchangeServer();

    renderWithProviders(<BrowserHandoffPage />);

    expect(await screen.findByText("Secure link unavailable")).toBeInTheDocument();
    expect(tickets).toEqual([]);
    expect(screen.getByRole("link", { name: "Sign in instead" })).toHaveAttribute(
      "href",
      "/login",
    );
  });
});
