/** A connector write waiting on the user: the `connector_approval` card the server
 * sends — the connector, its tool, the exact arguments — and its Approve, Always allow, Deny; a settled one says so. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { transformActionCards, type BackendActionCard } from "@/services/actionCards";
import type { ActionCard } from "@/types/session";

import { ConnectorApprovalCard } from "./ConnectorApprovalCard";

afterEach(cleanup);

function card(connector: Record<string, unknown>, extra: Record<string, unknown> = {}): ActionCard {
  return transformActionCards([{
    kind: "connector_approval", offer_id: "p1", expires_at: new Date(Date.now() + 3600_000).toISOString(),
    connection_ids: ["c1"],
    connector: { connection_id: "c1", connector: "Notion", provider_slug: "notion", tool: "notion-create-pages", args: { title: "Launch notes", parent: { page_id: "x" } }, ...connector },
    ...extra,
  } as BackendActionCard])![0];
}

function mount(c: ActionCard, { live = true, onDecide = vi.fn() } = {}) {
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <ConnectorApprovalCard card={c} live={live} onDecide={onDecide} />
    </IntlProvider>,
  );
  return onDecide;
}

describe("ConnectorApprovalCard", () => {
  it("names the tool and its arguments; each button sends its decision with its label", () => {
    const c = card({ can_always: true })
    const onDecide = mount(c);
    expect(screen.getByText("Run notion-create-pages in Notion?")).toBeTruthy();
    expect(screen.getByTestId("connector-call-args").textContent).toContain("Launch notes");
    expect(screen.getByTestId("connector-call-args").textContent).toContain('{"page_id":"x"}');
    fireEvent.click(screen.getByRole("button", { name: "Always allow" }));
    expect(onDecide).toHaveBeenCalledWith(c, "approve_always", "Always allow");
    fireEvent.click(screen.getByRole("button", { name: "Deny" }));
    expect(onDecide).toHaveBeenLastCalledWith(c, "deny", "Deny");
  });

  it("a connector's own arguments stay exactly as the tool gets them", () => {
    mount(card({ args: { due: "2026-12-20T09:00:00+00:00" } }));
    expect(screen.getByTestId("connector-call-args").textContent).toContain("2026-12-20T09:00:00+00:00");
  });

  it("a destructive tool says it can delete and offers no Always allow", () => {
    mount(card({ destructive: true, can_always: true }));
    expect(screen.getByText("Can delete")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Approve" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Always allow" })).toBeNull();
  });

  it("Postory's own changes held for a click name no connection: no Always allow, no tool settings", () => {
    const onDecide = mount(card({ connection_id: "", connector: "Postory", provider_slug: null, tool: "schedule",
      args: { targets: ["Launch day"], at: "2026-12-20T09:00:00+00:00" }, can_always: false }, { connection_ids: [] }));
    expect(screen.getByText("Run schedule in Postory?")).toBeTruthy();
    // Its time as the chat shows a scheduled one (the reader's zone and locale), never the raw instant.
    expect(screen.getByTestId("connector-call-args").textContent).toContain("Sun 9:00 AM");
    expect(screen.getByTestId("connector-call-args").textContent).not.toContain("2026-12-20T");
    // Its fields by name and a list as words, never a field's code name or JSON brackets.
    const rows = screen.getByTestId("connector-call-args");
    expect(rows.textContent).toContain("When");
    expect(rows.textContent).toContain("PostsLaunch day");
    expect(rows.textContent).not.toContain("[");
    expect(rows.textContent).not.toContain("targets");
    expect(screen.queryByRole("button", { name: "Always allow" })).toBeNull();
    expect(screen.queryByText("Tool settings")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onDecide).toHaveBeenCalledWith(expect.anything(), "approve", "Approve");
  });

  it("several of Postory's own held changes: each one's fields named, settings as words", () => {
    mount(card({ connection_id: "", connector: "Postory", provider_slug: null, tool: "schedule, set settings",
      args: {
        "1. schedule": { targets: ["Launch day", "Recap"], at: "2026-12-20T09:00:00+00:00" },
        "2. set settings": { targets: ["Recap"], settings: [{ key: "reply_settings", value: "following" }], first_comment: true },
      }, can_always: false }, { connection_ids: [] }));
    const rows = screen.getByTestId("connector-call-args").textContent ?? "";
    expect(rows).toContain("Posts: Launch day, Recap; When: Sun 9:00 AM");
    expect(rows).toContain("Settings: Reply settings: following; First comment: true");
    expect(rows).not.toContain("{");
  });

  it("settled or replaced, it says where it stands and offers no button", async () => {
    mount(card({ status: "done" }));
    expect(screen.getByText("Approved")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
    cleanup();
    mount(card({ status: "stale" }));
    expect(screen.getByText("The tool changed since. Ask again.")).toBeTruthy();
    cleanup();
    mount(card({ status: "gone" }));  // its connector was disconnected before a click
    expect(screen.getByText("No longer available.")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
    cleanup();
    mount(card({}, { expires_at: new Date(Date.now() - 1000).toISOString() }));
    expect(await screen.findByText("Expired. Ask again.")).toBeTruthy();
    cleanup();
    mount(card({}), { live: false });
    expect(screen.getByText("Not run. A later reply replaced this request.")).toBeTruthy();
  });
});
