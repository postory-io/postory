/**
 * The own server's sign-in pages, left half: whose server this is, the product's
 * loop, the networks, and how signing in works here (the owner's setup code, the
 * server's reset command) — no creators' wall, no price.
 */
import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const authApi = vi.hoisted(() => ({ getRegistrationStatus: vi.fn() }));
vi.mock("@/services/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/auth")>()),
  getRegistrationStatus: authApi.getRegistrationStatus,
}));

import { setPathname } from "@/test/setup";
import { renderWithProviders } from "@/test/render";

import { OwnServerShowcase, RESET_COMMAND } from "./OwnServerShowcase";

const LOOP = { poster: "/videos/home/agent.webp", webm: "/videos/home/agent.webm" };

const status = (ownerAwaited: boolean) =>
  authApi.getRegistrationStatus.mockResolvedValue({ registration_enabled: ownerAwaited, owner_code_required: ownerAwaited });

describe("OwnServerShowcase", () => {
  beforeEach(() => authApi.getRegistrationStatus.mockReset());

  it("names the server, shows the loop and, with no owner yet, the setup code and the reset command", async () => {
    status(true);
    setPathname("/register");
    renderWithProviders(<OwnServerShowcase loop={LOOP} />);

    expect(screen.getByRole("heading", { name: "Your own Postory server." })).toBeInTheDocument();
    expect(screen.getByAltText("The Postory Agent plans next week’s posts from one message")).toBeInTheDocument();
    const how = screen.getByRole("region", { name: "How sign-in works here" });
    expect(await screen.findByText("The owner signs up first")).toBeInTheDocument();
    expect(how).toHaveTextContent("With the setup code from setup.sh: OWNER_CODE in .env.");
    expect(how).toHaveTextContent(RESET_COMMAND);
    expect(screen.getByRole("button", { name: "Copy text" })).toBeInTheDocument();
    expect(screen.queryByText(/Loved by creators|\$\d/)).not.toBeInTheDocument();
  });

  it("drops the owner's step once the server has an owner, and the loop with no file for it", async () => {
    status(false);
    setPathname("/login");
    const { container } = renderWithProviders(<OwnServerShowcase />);
    expect(container.querySelector(".pa-own-loop")).toBeNull();
    expect(await screen.findByText("Reset a password on the server")).toBeInTheDocument();
    await vi.waitFor(() => expect(authApi.getRegistrationStatus).toHaveBeenCalled());
    expect(screen.queryByText("The owner signs up first")).not.toBeInTheDocument();
  });
});
