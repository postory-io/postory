/**
 * The X card's account-data affordances.
 *
 * Three rules, each of which was a real regression risk when the Data drawer
 * replaced the old import modal, and each of which had to be re-pinned when
 * the card became a divided row list:
 *
 * 1. Every X, Threads and Bluesky OWNER reaches the channel's data through the
 *    `Account data` row, which says when the data was last refreshed. The
 *    import button and the auto-update row went with the import product;
 * "Refresh now" lives on the Data page.
 * 2. `Refresh Data` is gone from the X menu. It must stay on the platforms that
 *    still have it.
 * 3. Data state NEVER enters the badge chain. An import in flight is not a
 *    connection problem, and letting it in would outrank a dead token.
 *    This asserts that the new state is not in the chain at all.
 */
import { describe, expect, it, vi } from "vitest";

import { renderWithAuth } from "@/test/render/auth";
import { fireEvent, screen } from "@/test/render";
import {
  makeLinkedInConnector,
  makeThreadsConnector,
  makeXConnector,
  processingConnector,
} from "@/test/factories/connectors";
import type { ConnectorDataSummary } from "@/types/accountData";
import type { ConnectorResponse } from "@/types/connector";

import { ConnectorCard } from "./ConnectorCard";

const X_PLATFORM_INFO = { id: "x", name: "X", iconSlug: "x" };
const THREADS_PLATFORM_INFO = { id: "threads", name: "Threads", iconSlug: "threads" };
const LINKEDIN_PLATFORM_INFO = { id: "linkedin", name: "LinkedIn", iconSlug: "linkedin" };

function dataSummary(
  overrides: Partial<ConnectorDataSummary> = {},
): ConnectorDataSummary {
  return {
    posts: 312,
    replies: 128,
    last_updated_at: "2026-09-10T08:00:00Z",
    refreshed_at: "2026-09-10T08:00:00Z",
    active_run: null,
    ...overrides,
  };
}

function renderCard(connection: ConnectorResponse, platform = X_PLATFORM_INFO) {
  return renderWithAuth(
    <ConnectorCard
      platform={platform}
      connection={connection}
      onDisconnect={vi.fn()}
      isDisconnecting={false}
    />,
  );
}

function openMenu() {
  // Radix opens its dropdown on pointerdown, not click.
  fireEvent.pointerDown(screen.getByTestId("connector-menu"), {
    button: 0,
    ctrlKey: false,
  });
}

describe("the Data affordance", () => {
  it("has no Import data button and no auto-update row", () => {
    renderCard(makeXConnector({ data_summary: dataSummary() }));
    expect(screen.queryByTestId("connector-data-button")).not.toBeInTheDocument();
    expect(screen.queryByTestId("connector-autoupdate-row")).not.toBeInTheDocument();
    expect(screen.queryByText("Import data")).not.toBeInTheDocument();
  });

  it("points the Account data row at the Data page", () => {
    const connection = makeXConnector({ data_summary: dataSummary() });
    renderCard(connection);
    expect(screen.getByTestId("connector-data-link")).toHaveAttribute(
      "href",
      `/accounts/${connection.id}/data`,
    );
  });

  it("keeps the Account data row when the account has no summary yet", () => {
    // A connection made before the archive existed carries no digest. The row
    // is the only route to the Data page, so it stays — but it must not claim
    // "0 posts · 0 replies", which reads as data loss rather than "not
    // imported".
    const connection = makeXConnector({ data_summary: null });
    renderCard(connection);
    expect(screen.getByTestId("connector-data-link")).toHaveAttribute(
      "href",
      `/accounts/${connection.id}/data`,
    );
    expect(screen.queryByTestId("connector-data-line")).not.toBeInTheDocument();
  });

  it("says a refresh is running, and a writing profile rebuild as such", () => {
    const { unmount } = renderCard(
      makeXConnector({
        data_summary: dataSummary({ active_run: { id: "run-1", kind: "refresh", pct: 43 } }),
      }),
    );
    expect(screen.getByTestId("connector-data-line")).toHaveTextContent("Refreshing data");
    unmount();
    renderCard(
      makeXConnector({
        data_summary: dataSummary({ active_run: { id: "run-2", kind: "voice", pct: 10 } }),
      }),
    );
    expect(screen.getByTestId("connector-data-line")).toHaveTextContent("Refreshing writing profile");
  });

  it("says when the data was last refreshed, or that there is none yet", () => {
    const { unmount } = renderCard(makeXConnector({ data_summary: dataSummary() }));
    const line = screen.getByTestId("connector-data-line");
    expect(line).toHaveAttribute("data-state", "idle");
    expect(line).toHaveTextContent(/^312 posts · Data refreshed Sep 10, \d{1,2}:00/);
    unmount();
    renderCard(makeXConnector({ data_summary: dataSummary({ posts: 0, refreshed_at: null }) }));
    expect(screen.getByTestId("connector-data-line")).toHaveTextContent("No data yet");
  });

  it("keeps the Account data row while a new account is still being set up", () => {
    // `processing` used to REPLACE the row list with its progress block, so a
    // just-connected account had no route to its data page at all during the
    // minutes the first analysis runs — the state in which a user is most
    // likely to go looking for one. The rows are present and inert.
    renderCard(processingConnector("fetching_posts", "x", { data_summary: null }));
    const row = screen.getByTestId("connector-data-link");
    expect(row).toBeInTheDocument();
    expect(row).not.toHaveAttribute("href");
  });

  it("gives Threads the same Account data row as X", () => {
    renderCard(makeThreadsConnector(), THREADS_PLATFORM_INFO);
    expect(screen.getByTestId("connector-data-link")).toBeInTheDocument();
    expect(screen.queryByTestId("connector-data-button")).not.toBeInTheDocument();
  });
});

describe("a problem state", () => {
  // A dead token, a slot suspension or a failed analysis keeps the healthy
  // card's shape: a notice row on top of the same rows, and the state's own fix
  // as the card's one action. Disconnect is only in the ⋮ menu.
  it.each([
    ["token", { token_status: "expired" }, "Reconnect"],
    ["suspended", { suspended: true }, "Get more channels"],
    ["analysis", { processing_status: "error" }, "Retry"],
  ] as const)("%s keeps the X rows and offers its fix", (kind, overrides, action) => {
    renderCard(makeXConnector({ data_summary: dataSummary(), ...overrides }));

    expect(screen.getByTestId("connector-problem-notice")).toHaveAttribute("data-state", kind);
    expect(screen.getByText("Channel settings")).toBeInTheDocument();
    expect(screen.getByTestId("connector-data-link")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: action })).toBeInTheDocument();
    expect(screen.queryByTestId("connector-data-button")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Disconnect/ })).not.toBeInTheDocument();
  });


  it("keeps the Threads Account data row under a dead token", () => {
    renderCard(makeThreadsConnector({ token_status: "expired" }), THREADS_PLATFORM_INFO);
    expect(screen.getByTestId("connector-problem-notice")).toBeInTheDocument();
    expect(screen.getByTestId("connector-data-link")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reconnect" })).toBeInTheDocument();
  });
});

describe("Refresh Data", () => {
  it("is gone from the X menu", () => {
    renderCard(makeXConnector({ data_summary: dataSummary() }));
    openMenu();
    expect(screen.getByText("Reconnect")).toBeInTheDocument();
    expect(screen.queryByText("Refresh Data")).not.toBeInTheDocument();
  });

  it("still exists on Threads, whose voice still comes from its analysis", () => {
    // The control for the sibling assertion above: if the menu never opened,
    // this fails too rather than letting the X case pass vacuously.
    renderCard(makeThreadsConnector(), THREADS_PLATFORM_INFO);
    openMenu();
    expect(screen.getByText("Refresh Data")).toBeInTheDocument();
  });

  it("a LinkedIn card opens its Channel settings like every network, with no Data row", () => {
    const connection = makeLinkedInConnector();
    renderCard(connection, LINKEDIN_PLATFORM_INFO);
    expect(screen.getByRole("link", { name: /Channel settings/ })).toHaveAttribute(
      "href",
      `/accounts/${connection.id}`,
    );
    expect(screen.queryByTestId("connector-data-link")).toBeNull();
  });

  it("is gone from the LinkedIn menu: LinkedIn imports no data", () => {
    // It posted the LinkedIn id to the Threads retry, which marked the row expired.
    renderCard(makeLinkedInConnector(), LINKEDIN_PLATFORM_INFO);
    openMenu();
    expect(screen.getByText("Reconnect")).toBeInTheDocument();
    expect(screen.queryByText("Refresh Data")).not.toBeInTheDocument();
  });
});

describe("the badge chain", () => {
  it("still says Connected while a refresh is running", () => {
    renderCard(
      makeXConnector({
        data_summary: dataSummary({
          active_run: { id: "run-1", kind: "refresh", pct: 43 },
        }),
      }),
    );

    const badge = screen.getByTestId("connector-status");
    expect(badge).toHaveAttribute("data-state", "connected");
    expect(badge).toHaveTextContent("Connected");
  });

  it("lets a dead token outrank a running refresh", () => {
    // The whole point of keeping data state out of the chain: a card with an
    // expired token must still shout about the token.
    renderCard(
      makeXConnector({
        token_status: "expired",
        data_summary: dataSummary({
          active_run: { id: "run-1", kind: "refresh", pct: 43 },
        }),
      }),
    );

    expect(screen.getByTestId("connector-status")).toHaveAttribute(
      "data-state",
      "reconnect",
    );
  });
});

describe("an account held on Postory Cloud", () => {
  it("has no Account data row: its data is read there", () => {
    renderCard(makeXConnector({ data_summary: dataSummary(), manage_url: "https://cloud.example/settings/channels" }));
    expect(screen.queryByTestId("connector-data-link")).toBeNull();
  });
});
