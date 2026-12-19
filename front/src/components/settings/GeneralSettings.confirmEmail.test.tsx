/**
 * An account that works with its address unconfirmed (an own server's owner) asks the server for a link
 * that confirms it, from Settings → General; an account with nothing to confirm sees no such line.
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { AuthContext } from "@/contexts/AuthContext";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWithProviders } from "@/test/render";
import { makeAuthValue } from "@/test/render/providers";

import { GeneralSettings } from "./GeneralSettings";

function renderFor(email_confirmable: boolean) {
  return renderWithProviders(
    <AuthContext.Provider value={makeAuthValue({ user: makeUser({ email_confirmable }) })}>
      <GeneralSettings />
    </AuthContext.Provider>,
  );
}

describe("Settings → General: confirming the address", () => {
  it("sends the link and says where to open it", async () => {
    const requests = captureRequests();
    server.use(http.post(api("/api/auth/confirm-email"), () => HttpResponse.json({ message: "sent" })));
    renderFor(true);

    expect(screen.getByTestId("email-confirm")).toHaveTextContent("Not confirmed");
    await userEvent.click(screen.getByRole("button", { name: "Send confirmation link" }));

    expect(await screen.findByText("Sent. Open the link in this browser.")).toBeInTheDocument();
    expect(await requests.matching("/api/auth/confirm-email")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Send confirmation link" })).toBeNull();
  });

  it("shows nothing to an account with nothing to confirm", () => {
    renderFor(false);
    expect(screen.queryByTestId("email-confirm")).toBeNull();
  });
});
