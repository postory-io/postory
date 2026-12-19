import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";

import { connector } from "@/test/factories/connectors";
import { listGrants } from "@/services/mcp";
import { getTelegramStatus } from "@/services/telegram";
import type { ConnectorResponse } from "@/types/connector";
import { TIPS, type TipScope } from "./tipDefinitions";
import { useTipEngine } from "./useTipEngine";

vi.mock("@/services/mcp", () => ({ listGrants: vi.fn() }));
vi.mock("@/services/telegram", () => ({ getTelegramStatus: vi.fn() }));

const STORAGE = "postory:tips-tracker";
function leaveOnly(id: number) {
  localStorage.setItem(STORAGE, JSON.stringify({ lastShownAt: 0, tips: Object.fromEntries(
    TIPS.filter((tip) => tip.id !== id).map((tip) => [tip.id, { showCount: 999, lastShownAt: 0 }]),
  ) }));
}
function scope(connectors: ConnectorResponse[]): TipScope {
  return { surface: "posts", studioSource: "assist", connectors };
}

beforeEach(() => {
  localStorage.removeItem(STORAGE);
  vi.spyOn(Math, "random").mockReturnValue(0);
  vi.mocked(listGrants).mockResolvedValue({ grants: [], access_paused: false, available_scopes: [], require_browser_approval: false, server_url: "/api/mcp" });
  vi.mocked(getTelegramStatus).mockResolvedValue({ connected: true });
});
afterEach(() => vi.restoreAllMocks());

describe("tip context from actual account state", () => {
  it.each(["threads", "bluesky"])("offers the AI-app connection tip to a %s-only account", async (platform) => {
    leaveOnly(30);
    const { result } = renderHook(() => useTipEngine(true, 1, scope([connector({ platform })])));
    await waitFor(() => expect(result.current.activeTip?.id).toBe(30));
  });

  it("does not count a suspended, paused or expired account as a second publishing account", async () => {
    leaveOnly(40);
    const accounts = [connector(), connector({ suspended: true }), connector({ is_plan_paused: true }), connector({ token_status: "expired" })];
    const { result } = renderHook(() => useTipEngine(true, 1, scope(accounts)));
    await waitFor(() => expect(getTelegramStatus).toHaveBeenCalled());
    await act(async () => {});
    expect(result.current.activeTip).toBeNull();
  });

  it("offers multi-account versions for two usable publishing accounts", async () => {
    leaveOnly(40);
    const { result } = renderHook(() => useTipEngine(true, 1, scope([connector(), connector({ platform: "bluesky" })])));
    await waitFor(() => expect(result.current.activeTip?.id).toBe(40));
  });

  it("does not infer imported post history from a connection's old fetched count", async () => {
    leaveOnly(38);
    const { result } = renderHook(() => useTipEngine(true, 1, scope([connector({ posts_fetched_count: 100, data_summary: null })])));
    await waitFor(() => expect(getTelegramStatus).toHaveBeenCalled());
    await act(async () => {});
    expect(result.current.activeTip).toBeNull();
  });

  it("shows the imported-history tip from the current archive count", async () => {
    leaveOnly(38);
    const summary: NonNullable<ConnectorResponse["data_summary"]> = {
      posts: 10, replies: 0, last_updated_at: null, active_run: null,
      refreshed_at: null,
    };
    const { result } = renderHook(() => useTipEngine(true, 1, scope([connector({ data_summary: summary })])));
    await waitFor(() => expect(result.current.activeTip?.id).toBe(38));
  });

  it.each([
    [{ connected: false }, 19],
    [{ connected: false, available: false }, null],
  ])("offers the Telegram tip only where the server has a bot (%j)", async (status, tip) => {
    leaveOnly(19);
    vi.mocked(getTelegramStatus).mockResolvedValue(status);
    const { result } = renderHook(() => useTipEngine(true, 1, scope([])));
    await waitFor(() => expect(getTelegramStatus).toHaveBeenCalled());
    await act(async () => {});
    expect(result.current.activeTip?.id ?? null).toBe(tip);
  });
});
