/** The bar's notices slot reads `/api/home/attention` itself and shows what needs the user, or nothing. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";

import { TopBarNotices } from "./TopBarNotices";

function attention(body: object) {
  return http.get(api("/api/home/attention"), () =>
    HttpResponse.json({ accounts: [], attention: [], failed_replies: [], scope_connection_id: null, ...body }),
  );
}

function renderNotices(user = makeUser()) {
  return renderWith(<TopBarNotices />, { auth: { user } });
}

describe("TopBarNotices", () => {
  it("asks an account-less user to connect, and shows nothing for a healthy one", async () => {
    server.use(attention({}));
    const { unmount } = renderNotices();
    expect(await screen.findByTestId("start-attention-chip")).toHaveTextContent("Connect your first channel");
    expect(screen.getByTestId("start-attention")).toHaveAttribute("data-ready", "true");
    unmount();

    server.use(
      attention({
        accounts: [{ connection_id: "c1", platform: "x", handle: "v", needs_reconnect: false, suspended: false }],
      }),
    );
    renderNotices();
    await waitFor(() => expect(screen.getByTestId("start-attention")).toHaveAttribute("data-ready", "true"));
    expect(screen.queryByTestId("start-attention-chip")).toBeNull();
  });

  it("names an expired account in the chip and lists it with Reconnect", async () => {
    server.use(
      attention({
        accounts: [
          { connection_id: "c1", platform: "x", handle: "v", needs_reconnect: true, reconnect_reason: "expired", suspended: false },
        ],
        attention: [{ key: "reconnect", count: 1 }],
      }),
    );
    renderNotices();
    const chip = await screen.findByTestId("start-attention-chip");
    expect(chip).toHaveTextContent("Reconnect @v — publishing paused");
    await userEvent.click(chip);
    const list = screen.getByTestId("start-attention-list");
    expect(within(list).getByRole("button", { name: "Reconnect" })).toBeInTheDocument();
  });

  it("asks an unverified user to verify, without reading attention", async () => {
    renderNotices(makeUser({ is_email_verified: false }));
    expect(await screen.findByTestId("start-attention-chip")).toHaveTextContent("Verify your email");
  });
});
