/**
 * Connected apps, one row per AI app.
 *
 * - grants group by the server's `app_family`; an unknown app groups by its
 *   own name, so two different unknown apps are never one row;
 * - claude.ai and ChatGPT say "(web, desktop, mobile)": one connection serves
 *   all three and nothing tells them apart;
 * - the server's `older` grants fold away, and "Disconnect older" asks first,
 *   then hands the group key to the prune.
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";
import type { McpGrant } from "@/services/mcp";

import { groupGrants, groupKey } from "./aiAppFamilies";
import { McpGrantGroup } from "./McpGrantGroup";

function grant(overrides: Partial<McpGrant> = {}): McpGrant {
  return {
    id: "g1",
    client_id: "c1",
    client_name: "Claude",
    app_family: "claude",
    older: false,
    scopes: ["postory:read", "postory:drafts"],
    grantable_scopes: ["postory:read", "postory:drafts"],
    status: "active",
    credentials_status: "active",
    created_at: "2026-09-13T10:00:00Z",
    last_used_at: null,
    last_used_tool: null,
    cancelled_schedules: 0,
    queued_schedules: 0,
    x_handles: [],
    ...overrides,
  };
}

describe("groupGrants", () => {
  it("groups by family, most recently active app first, older ones apart", () => {
    const groups = groupGrants([
      grant({ id: "a", last_used_at: "2026-10-20T10:00:00Z" }),
      grant({ id: "b", older: true, created_at: "2026-08-01T10:00:00Z" }),
      grant({ id: "c", client_name: "ChatGPT", app_family: "chatgpt", last_used_at: "2026-10-23T10:00:00Z" }),
      grant({ id: "d", last_used_at: "2026-10-22T10:00:00Z", created_at: "2026-10-01T10:00:00Z" }),
    ]);
    expect(groups.map((g) => g.key)).toEqual(["chatgpt", "claude"]);
    const claude = groups[1];
    expect(claude.current.map((g) => g.id)).toEqual(["d", "a"]);
    expect(claude.older.map((g) => g.id)).toEqual(["b"]);
    expect(claude.lastUsedAt).toBe("2026-10-22T10:00:00Z");
    expect(claude.family.label).toBe("Claude");
  });

  it("keeps two different unknown apps apart and names them by their own name", () => {
    const groups = groupGrants([
      grant({ id: "x", client_name: "Acme Agent", app_family: "other" }),
      grant({ id: "y", client_name: "Other Bot", app_family: "other" }),
    ]);
    expect(groups.map((g) => g.key).sort()).toEqual(["other:Acme Agent", "other:Other Bot"]);
    expect(groups.map((g) => g.family.label).sort()).toEqual(["Acme Agent", "Other Bot"]);
  });

  it("builds the server's key, and reads a missing family as other", () => {
    expect(groupKey({ app_family: "claude_code", client_name: "Claude Code (x)" })).toBe("claude_code");
    expect(groupKey({ app_family: null, client_name: " Acme " })).toBe("other:Acme");
  });
});

function renderGroup(grants: McpGrant[], onPruneOlder = vi.fn(async () => {})) {
  const [group] = groupGrants(grants);
  renderWithProviders(
    <McpGrantGroup
      group={group}
      pruneBusy={false}
      onPruneOlder={onPruneOlder}
      renderCard={(g) => <div key={g.id} data-testid="card">{g.id}</div>}
    />
  );
  return onPruneOlder;
}

describe("McpGrantGroup", () => {
  it("one connection: opens by default and names every surface it serves", () => {
    renderGroup([grant()]);
    expect(screen.getByText("(web, desktop, mobile)")).toBeInTheDocument();
    expect(screen.getByTestId("mcp-group-meta")).toHaveTextContent(/^1 connection · not used yet$/);
    expect(screen.getAllByTestId("card")).toHaveLength(1);
  });

  it("Claude Code is its own app, with no surfaces suffix", () => {
    renderGroup([grant({ client_name: "Claude Code (postory)", app_family: "claude_code" })]);
    expect(screen.getByText("Claude Code")).toBeInTheDocument();
    expect(screen.queryByTestId("mcp-group-surfaces")).toBeNull();
  });

  it("several connections: starts closed, folds the older ones, prunes after a confirm", async () => {
    const user = userEvent.setup();
    const onPrune = renderGroup([
      grant({ id: "new" }),
      grant({ id: "old1", older: true, queued_schedules: 2 }),
      grant({ id: "old2", older: true, queued_schedules: 1 }),
    ]);
    expect(screen.queryByTestId("card")).toBeNull();
    expect(screen.getByTestId("mcp-group-meta")).toHaveTextContent(/^3 connections · /);

    await user.click(screen.getByRole("button", { name: /Claude/ }));
    expect(screen.getAllByTestId("card").map((el) => el.textContent)).toEqual(["new"]);

    await user.click(screen.getByTestId("mcp-group-older-toggle"));
    expect(screen.getAllByTestId("card").map((el) => el.textContent)).toEqual(["new", "old1", "old2"]);

    await user.click(screen.getByTestId("mcp-group-prune"));
    expect(onPrune).not.toHaveBeenCalled();
    expect(screen.getByText("Disconnect 2 older Claude connections?")).toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).not.toHaveTextContent("Anything these created stays");
    expect(screen.getByTestId("mcp-group-prune-queued").textContent).toBe(
      "3 queued posts from these connections will be cancelled."
    );
    await user.click(screen.getByRole("button", { name: "Disconnect older" }));
    expect(onPrune).toHaveBeenCalledTimes(1);
  });
});
