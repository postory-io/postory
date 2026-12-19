/** The composer's account stack: a suspended account (over the plan's cap) is listed but not pickable. */
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders, screen, within } from "@/test/render";
import { makeConnector, makeXConnector } from "@/test/factories";
import { networksCatalog } from "@/test/factories/networks";
import { setNetworksCatalog } from "@/lib/networkLimits";

import { AccountStackPicker } from "./AccountStackPicker";

const reconnectChannel = vi.hoisted(() => vi.fn());
vi.mock("@/components/connectors/reconnect", () => ({ reconnectChannel }));


describe("AccountStackPicker reconnect marks", () => {
  it("badges only the account whose token needs reconnecting, on the stack and its row, with a Reconnect that opens its connect flow here", async () => {
    const live = makeXConnector({ id: "c1", platform_username: "live", token_status: "valid" });
    const dead = makeXConnector({ id: "c2", platform_username: "dead", token_status: "revoked" });
    const user = userEvent.setup();
    renderWithProviders(<AccountStackPicker accounts={[live, dead]} selectedIds={["c1", "c2"]} onChange={vi.fn()} />);

    const stack = screen.getByTestId("composer-account-stack");
    expect(stack).toHaveAccessibleName("New posts go to @live, @dead. @dead needs reconnecting before posts can go out.");
    expect(within(stack).getAllByTestId("account-reconnect-badge")).toHaveLength(1);

    await user.click(stack);
    const deadRow = screen.getByRole("checkbox", { name: /@dead/ });
    expect(deadRow).toBeEnabled();
    expect(deadRow).toHaveTextContent("Needs reconnecting");
    expect(within(deadRow).getByTestId("account-reconnect-badge")).toBeInTheDocument();
    const liveRow = screen.getByRole("checkbox", { name: /@live/ });
    expect(within(liveRow).queryByTestId("account-reconnect-badge")).toBeNull();
    expect(liveRow).not.toHaveTextContent("Needs reconnecting");
    await user.click(screen.getByRole("button", { name: "Reconnect" }));
    expect(reconnectChannel).toHaveBeenCalledWith({ platform: "x", connectionId: "c2" }, "chat_accounts");
  });

  it("marks nothing when every account is live", () => {
    const live = makeXConnector({ id: "c1", platform_username: "live", token_status: "valid" });
    renderWithProviders(<AccountStackPicker accounts={[live]} selectedIds={["c1"]} onChange={vi.fn()} />);
    expect(screen.getByTestId("composer-account-stack")).toHaveAccessibleName("New posts go to @live");
    expect(screen.queryByTestId("account-reconnect-badge")).toBeNull();
  });
});

describe("AccountStackPicker names a Page and a LinkedIn member bare", () => {
  it("takes each network's handle prefix from the catalog", async () => {
    setNetworksCatalog(networksCatalog());
    const page = makeConnector({ id: "p1", platform: "facebook", platform_username: "qa.page", platform_display_name: "QA Page" });
    const member = makeConnector({ id: "l1", platform: "linkedin", platform_username: "Janet K", platform_display_name: null });
    const x = makeXConnector({ id: "x1", platform_username: "live" });
    const user = userEvent.setup();
    renderWithProviders(<AccountStackPicker accounts={[page, member, x]} selectedIds={["p1", "l1", "x1"]} onChange={vi.fn()} />);

    const stack = screen.getByTestId("composer-account-stack");
    expect(stack).toHaveAccessibleName("New posts go to qa.page, Janet K, @live");
    await user.click(stack);
    expect(screen.getByRole("checkbox", { name: /qa\.page/ })).not.toHaveTextContent("@qa.page");
    expect(screen.getByRole("checkbox", { name: /Janet K/ })).not.toHaveTextContent("@");
    setNetworksCatalog(networksCatalog());
  });
});
