/**
 * An admin reading another user's Studio chat: the cards name the owner's accounts
 * (the session GET's `board_connections`), never the admin's own, and offer no account picker; a
 * saved card's status is a plain pill, never a link into the admin's calendar; the Plan tab says the
 * owner's plan is not shown and never reads the admin's week. The owner's own chat is unchanged.
 */
import { http, HttpResponse } from "msw";
import { beforeEach, expect, it, vi } from "vitest";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { setRouteParams } from "@/test/setup";
import { makeConnector } from "@/test/factories/connectors";
import { connectorHandlers } from "@/test/msw/handlers/account";
import { scheduledPostHandlers } from "@/test/msw/handlers/scheduledPosts";
import { PostDetailPage } from "./page";
import { SESSION_ID, renderChatPage, sessionHandlers, wirePost, wireSession } from "./chatTestKit";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

beforeEach(() => setRouteParams({ id: SESSION_ID }));

const owners = makeConnector({ platform: "x", platform_username: "owner_handle" });
const admins = makeConnector({ platform: "x", platform_username: "admin_handle" });

// Past X's 280: the card's limit notice, whose Fit is the owner's alone.
const LONG = "Tea, brewed slowly. ".repeat(20);

function session(readOnly: boolean) {
  return wireSession({
    social_connection_id: owners.id,
    is_owner: !readOnly,
    owner_name: readOnly ? "Owner" : null,
    posts: [{
      ...wirePost("p1", { post: LONG, social_connection_id: owners.id }),
      saved_draft_id: "d1",
      placement: { state: "draft_saved", at: null, connection_ids: [owners.id], post_id: "d1" },
    } as unknown as ReturnType<typeof wirePost>],
    ...(readOnly ? {
      board_media: [],
      board_connections: [{
        id: owners.id, platform: "x", platform_user_id: owners.platform_user_id, platform_username: "owner_handle",
        platform_display_name: "Owner X", platform_avatar_url: null, verified_type: null,
      }],
    } : {}),
  } as Partial<ReturnType<typeof wireSession>>);
}

function render(readOnly: boolean) {
  const planReads: string[] = [];
  server.use(
    ...scheduledPostHandlers({ rows: [] }),
    ...sessionHandlers({ session: session(readOnly) }).handlers,
    http.get(api(`/api/sessions/${SESSION_ID}/plan`), ({ request }) => {
      const start = new URL(request.url).searchParams.get("start") ?? "";
      planReads.push(start);
      return HttpResponse.json({ start, end: start, accounts: [], items: [] });
    }),
    // The viewer's own accounts: the admin's, or the owner's on their own chat.
    ...connectorHandlers(readOnly ? [admins] : [owners]),
  );
  renderChatPage(<PostDetailPage />);
  return planReads;
}

async function card() {
  return within((await screen.findAllByTestId("session-post-card"))[0]);
}

it("an admin's read names the owner's account, offers no picker, links nowhere and shows no plan", async () => {
  const planReads = render(true);
  const view = await card();
  expect((await view.findAllByText("owner_handle")).length).toBeGreaterThan(0);
  expect(view.queryByText("admin_handle")).toBeNull();
  expect(view.queryByTestId("session-account-picker")).toBeNull();
  // Saved: its status pill, but no "Open in calendar" into the admin's own calendar.
  expect(view.getByTestId("post-card-status-strip")).toBeInTheDocument();
  expect(view.queryByTestId("post-card-status-link")).toBeNull();
  // Over the owner's X limit: said, never offered to fit.
  expect(view.getByText(/Over the X limit/)).toBeInTheDocument();
  expect(view.queryByRole("button", { name: /Split to fit/ })).toBeNull();

  await userEvent.setup().click(screen.getAllByRole("tab", { name: "Plan" })[0]);
  expect(await screen.findByTestId("studio-plan-read-only")).toHaveTextContent("The owner's plan isn't shown here.");
  expect(screen.queryByRole("button", { name: /open in calendar/i })).toBeNull();
  expect(screen.queryByRole("link", { name: /open in calendar/i })).toBeNull();
  expect(planReads).toEqual([]);
}, 15000);

it("the owner's own chat keeps its picker, its calendar link and its Plan", async () => {
  const planReads = render(false);
  const view = await card();
  expect(await view.findByTestId("session-account-picker")).toBeInTheDocument();
  expect(view.getByTestId("post-card-status-link")).toHaveAttribute("href", expect.stringContaining("d1"));
  expect(view.getByRole("button", { name: /Split to fit/ })).toBeInTheDocument();

  await userEvent.setup().click(screen.getAllByRole("tab", { name: "Plan" })[0]);
  await waitFor(() => expect(planReads.length).toBeGreaterThan(0));
  expect(screen.queryByTestId("studio-plan-read-only")).toBeNull();
}, 15000);
