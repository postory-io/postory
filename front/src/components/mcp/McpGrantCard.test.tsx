/**
 * Connected apps card: the same four permission rows as the consent page, and
 * the states a grant can be in.
 *
 * - a current grant: drafts ticked and locked, publish and data switchable;
 * - a grant made before drafts was always-on: drafts unticked with the line
 *   that says to re-add the app, and a publish row that says it cannot work
 *   without drafts (the server refuses publish tools without `postory:drafts`);
 * - a scope the app's registration does not allow: disabled, with the reason.
 *
 * Every note names an action that exists: the box above
 * when the requirement is one, re-adding Postory in the AI app when it is not.
 * "Reconnect the app" was neither.
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test/render";
import { nextGrantScopes } from "@/components/mcp/permissions";
import type { McpGrant } from "@/services/mcp";

import { McpGrantCard } from "./McpGrantCard";

const ALL = [
  "postory:read",
  "postory:drafts",
  "postory:publish",
  "postory:data",
  "postory:import",
];

function grant(overrides: Partial<McpGrant> = {}): McpGrant {
  return {
    id: "g1",
    client_id: "c1",
    client_name: "Claude",
    scopes: ALL,
    grantable_scopes: ALL,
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

interface CardOptions {
  accessPaused?: boolean;
  onPauseChange?: (paused: boolean) => Promise<void>;
}

function renderCard(
  value: McpGrant,
  onScopeChange = vi.fn(async () => {}),
  options: CardOptions = {}
) {
  renderWithProviders(
    <McpGrantCard
      grant={value}
      busy={false}
      accessPaused={options.accessPaused}
      onScopeChange={onScopeChange}
      onPauseChange={
        options.onPauseChange ?? vi.fn<(paused: boolean) => Promise<void>>(async () => {})
      }
      onDisconnect={vi.fn(async () => {})}
    />
  );
  return onScopeChange;
}

const box = (scope: string) => screen.getByTestId(`mcp-scope-${scope}`);

describe("McpGrantCard permissions", () => {
  it("shows reconnect guidance for expired credentials without hiding grant permissions", () => {
    renderCard(grant({ credentials_status: "reconnect_required" }));
    expect(screen.getByText(/Reconnect required/)).toBeInTheDocument();
    expect(box("postory:publish")).toBeEnabled();
    // A grant in this state makes no calls at all, so a line about what the
    // next call picks up would be a promise the card cannot keep.
    // The banner above is the only instruction that works here.
    expect(screen.queryByTestId("mcp-grant-refresh-note")).toBeNull();
  });

  it("says an added permission reaches an app that can still call on its next call", () => {
    // Both directions are the next call: a call's scopes are the live grant
    // intersected with a ceiling taken from the app's REGISTRATION, not from
    // the token it is holding (`back/app/mcp/auth.py`). The old copy promised
    // a wait of up to 24 hours, which is what left us unable to
    // publish from claude.ai.
    renderCard(grant());
    expect(screen.getByTestId("mcp-grant-refresh-note")).toHaveTextContent(
      "Adding one reaches the agent on its next call \u2014 no reconnect."
    );
    expect(
      screen.queryByTestId("mcp-grant-refresh-note")!.textContent
    ).not.toMatch(/24 hours|refresh/i);
  });

  it("shows an unfinished connection separately from revoked access", () => {
    renderCard(grant({ credentials_status: "awaiting_connection" }));
    expect(screen.getByText(/Finish connecting in your AI agent/)).toBeInTheDocument();
    expect(screen.queryByText(/Reconnect required/)).toBeNull();
  });

  it("shows the four rows with drafts locked on, and switches an optional one", async () => {
    const onScopeChange = renderCard(grant());

    expect(
      screen.getAllByRole("checkbox").map((node) => node.getAttribute("aria-label"))
    ).toEqual([
      "Postory drafts",
      "Publish & schedule posts to your connected channels",
      "Read your channel data",
      "Refresh channel data",
    ]);
    expect(box("postory:drafts")).toBeDisabled();
    expect(box("postory:drafts")).toHaveAttribute("data-state", "checked");
    expect(box("postory:publish")).toBeEnabled();
    // The app's own logo, resolved from its self-declared name.
    expect(screen.getByTestId("ai-client-logo")).toHaveAttribute("data-brand", "claude");

    await userEvent.setup().click(box("postory:data"));
    expect(onScopeChange).toHaveBeenCalledWith("postory:data", false);
  });

  it("says which channels the app reaches, and nothing without any", () => {
    renderCard(grant({ x_handles: ["@alpha · X", "Jane Doe · LinkedIn"] }));
    expect(screen.getByTestId("mcp-grant-reach")).toHaveTextContent("Reaches: @alpha · X, Jane Doe · LinkedIn");
  });

  it("shows no reach line without a channel", () => {
    renderCard(grant());
    expect(screen.queryByTestId("mcp-grant-reach")).toBeNull();
  });

  it("shows the Claude Code logo for a named local connection", () => {
    renderCard(grant({ client_name: "Claude Code (postory-local)" }));
    expect(screen.getByText("Claude Code (postory-local)")).toBeInTheDocument();
    expect(screen.getByTestId("ai-client-logo")).toHaveAttribute("data-brand", "claudeCode");
  });

  it("falls back to the generic MCP tile when the app is unknown", () => {
    renderCard(grant({ client_name: null }));
    expect(screen.getByTestId("ai-client-logo")).toHaveAttribute("data-brand", "mcp");
    expect(screen.getByTestId("mcp-logo-tile")).toBeInTheDocument();
  });

  it("asks a grant without drafts to reconnect, and says publish needs drafts", () => {
    renderCard(
      grant({
        scopes: ["postory:read", "postory:publish", "postory:data"],
        grantable_scopes: ["postory:read", "postory:publish", "postory:data"],
      })
    );

    expect(box("postory:drafts")).toBeDisabled();
    expect(box("postory:drafts")).toHaveAttribute("data-state", "unchecked");
    expect(screen.getByText(/connected without it/)).toBeInTheDocument();
    expect(screen.getByText(/Publishing also needs Postory drafts/)).toBeInTheDocument();
  });


  it("offers no setup guide when every permission was registered for", () => {
    renderCard(grant());
    expect(screen.queryByTestId("mcp-grant-guide")).toBeNull();
  });

  it("cannot switch import on while account data is off, and points at the box that fixes it", () => {
    renderCard(
      grant({ scopes: ["postory:read", "postory:drafts", "postory:publish"] })
    );

    expect(box("postory:data")).toHaveAttribute("data-state", "unchecked");
    expect(box("postory:import")).toHaveAttribute("data-state", "unchecked");
    expect(box("postory:import")).toBeDisabled();
    // "Read your channel data" IS a live box on this card here, so the note
    // names it. The old line said "Reconnect the app to use it" — an
    // instruction nothing in Postory can carry out.
    expect(box("postory:data")).toBeEnabled();
    expect(screen.getByText("Tick Read your channel data to use this.")).toBeInTheDocument();
    expect(screen.queryByText(/Reconnect the app to use it/)).toBeNull();
  });

  it("falls back to re-adding the app when the requirement is not a box either", () => {
    renderCard(
      grant({
        scopes: ["postory:read", "postory:drafts"],
        // The app registered for import but not for the data scope it needs:
        // neither row can be switched on here, so the only way through is
        // removing Postory in the AI app and adding it again.
        grantable_scopes: ["postory:read", "postory:drafts", "postory:import"],
      })
    );

    expect(box("postory:data")).toBeDisabled();
    expect(
      screen.getByText(
        "Getting channel data also needs Read your channel data, which this agent doesn’t have. To turn it on, remove Postory in your AI agent and add it again."
      )
    ).toBeInTheDocument();
    expect(screen.queryByText(/Tick Read your channel data/)).toBeNull();
  });

  it("unticking account data sends import away with it", async () => {
    const onScopeChange = renderCard(grant());

    await userEvent.setup().click(box("postory:data"));

    // The card reports the box that moved; the list the PATCH sends is
    // `nextGrantScopes(grant.scopes, scope, false)` in `McpSettings`, which
    // drops the rows that cannot work without it (`permissions.test.ts`).
    expect(onScopeChange).toHaveBeenCalledWith("postory:data", false);
    expect(nextGrantScopes(ALL, "postory:data", false)).toEqual([
      "postory:read",
      "postory:drafts",
      "postory:publish",
    ]);
  });
});

/**
 * Pausing ONE app: between the account-wide switch and disconnecting. The
 * backend keeps a paused grant `active` (`services/mcp_grant_pause.py`), so the
 * permission boxes must stay live — pausing is not revoking.
 */
describe("McpGrantCard pause", () => {
  it("offers to pause a running app", async () => {
    const onPauseChange = vi.fn<(paused: boolean) => Promise<void>>(async () => {});
    renderCard(grant(), undefined, { onPauseChange });

    const button = screen.getByTestId("mcp-grant-pause");
    expect(button.textContent).toBe("Pause this agent");
    expect(screen.queryByTestId("mcp-grant-app-paused")).toBeNull();

    await userEvent.setup().click(button);
    expect(onPauseChange).toHaveBeenCalledWith(true);
  });

  it("badges a paused app, says what a pause costs, and keeps its scopes editable", async () => {
    const onPauseChange = vi.fn<(paused: boolean) => Promise<void>>(async () => {});
    renderCard(grant({ paused_at: "2026-09-18T10:00:00Z" }), undefined, { onPauseChange });

    expect(screen.getByTestId("mcp-grant-app-paused").textContent).toBe("Paused");
    expect(screen.getByTestId("mcp-grant-app-paused-hint").textContent).toBe(
      "This agent can’t read or do anything until you resume it. Posts it already scheduled are skipped while it is paused."
    );
    // A paused grant is still `active`: taking a permission away must keep
    // working while it is stopped.
    expect(box("postory:publish")).toBeEnabled();

    const button = screen.getByTestId("mcp-grant-pause");
    expect(button.textContent).toBe("Resume");
    await userEvent.setup().click(button);
    expect(onPauseChange).toHaveBeenCalledWith(false);
  });

  it("is disabled while every app is paused, and says why", () => {
    renderCard(grant(), undefined, { accessPaused: true });

    expect(screen.getByTestId("mcp-grant-pause")).toBeDisabled();
    expect(screen.getByTestId("mcp-grant-pause-blocked").textContent).toBe(
      "AI access is paused for all agents"
    );
  });
});

describe("McpGrantCard queued posts", () => {
  it("confirms unticking Publish with nothing queued too (its feeds, repeats and Auto-plugs stop), no count", async () => {
    const onScopeChange = renderCard(grant({ queued_schedules: 0 }));
    const user = userEvent.setup();
    await user.click(box("postory:publish"));

    const dialog = await screen.findByTestId("mcp-unpublish-confirm");
    expect(dialog).toHaveTextContent(
      "Removing this permission stops the repeats and Auto-plugs this agent set and turns off its auto-scheduling RSS feeds. Ticking the box again won’t bring them back."
    );
    expect(screen.queryByTestId("mcp-unpublish-queued")).toBeNull();
    expect(onScopeChange).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Remove publishing" }));
    expect(onScopeChange).toHaveBeenCalledWith("postory:publish", false);
  });

  it("confirms unticking Publish with the queued count; Keep publishing changes nothing", async () => {
    const onScopeChange = renderCard(grant({ queued_schedules: 2 }));
    const user = userEvent.setup();
    await user.click(box("postory:publish"));

    const dialog = await screen.findByTestId("mcp-unpublish-confirm");
    expect(dialog).toHaveTextContent("Remove publishing from Claude?");
    expect(dialog).toHaveTextContent(
      "Removing this permission stops the repeats and Auto-plugs this agent set and turns off its auto-scheduling RSS feeds. Ticking the box again won’t bring them back."
    );
    expect(screen.getByTestId("mcp-unpublish-queued").textContent).toBe(
      "2 queued posts from this agent will be cancelled."
    );
    expect(onScopeChange).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Keep publishing" }));
    expect(onScopeChange).not.toHaveBeenCalled();
    expect(box("postory:publish")).toHaveAttribute("data-state", "checked");

    await user.click(box("postory:publish"));
    await user.click(await screen.findByRole("button", { name: "Remove and cancel posts" }));
    expect(onScopeChange).toHaveBeenCalledWith("postory:publish", false);
  });

  it("asks nothing when ticking Publish back on", async () => {
    const onScopeChange = renderCard(
      grant({ scopes: ALL.filter((scope) => scope !== "postory:publish"), queued_schedules: 3 })
    );
    await userEvent.setup().click(box("postory:publish"));
    expect(onScopeChange).toHaveBeenCalledWith("postory:publish", true);
  });

  it("says in the Disconnect dialog what a disconnect cancels, with the count", async () => {
    renderCard(grant({ queued_schedules: 1 }));
    await userEvent.setup().click(screen.getByRole("button", { name: "Disconnect" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Posts it scheduled are cancelled, repeats, Auto-plugs and auto-scheduling RSS feeds it set stop, and webhooks it created are turned off");
    expect(dialog).not.toHaveTextContent("Anything it already created stays");
    expect(screen.getByTestId("mcp-disconnect-queued").textContent).toBe(
      "1 queued post from this agent will be cancelled."
    );
  });

  it("shows no count in the Disconnect dialog when nothing is queued", async () => {
    renderCard(grant({ queued_schedules: 0 }));
    await userEvent.setup().click(screen.getByRole("button", { name: "Disconnect" }));
    await screen.findByRole("alertdialog");
    expect(screen.queryByTestId("mcp-disconnect-queued")).toBeNull();
  });
});
