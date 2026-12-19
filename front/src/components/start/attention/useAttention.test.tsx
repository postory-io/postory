/**
 * The header's attention chip re-reads `GET /api/home/attention` when the
 * connections change in this tab: a slot buy that reactivates a
 * paused account fires `CONNECTORS_CHANGED_EVENT`, and the chip must not keep
 * saying "paused by your plan limit" until a reload or window focus.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";

import { IntlWrapper } from "@/test/render/providers";
import { notifyConnectorsChanged } from "@/services/connectors";

const home = vi.hoisted(() => ({
  getHomeAttention: vi.fn<typeof import("@/services/home").getHomeAttention>(),
}));
vi.mock("@/services/home", () => home);

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: { email: "a@b.c", is_email_verified: true } }),
}));

import { useAttention } from "./useAttention";

beforeEach(() => {
  home.getHomeAttention.mockReset();
  home.getHomeAttention.mockResolvedValue({
    accounts: [],
    scopeConnectionId: null,
    attention: [],
    failedReplies: [],
    staleStyles: [],
    unansweredComments: [],
  });
});

describe("useAttention re-reads", () => {
  it("on CONNECTORS_CHANGED_EVENT, and stops listening once unmounted", async () => {
    const { unmount } = renderHook(() => useAttention(), { wrapper: IntlWrapper });
    await waitFor(() => expect(home.getHomeAttention).toHaveBeenCalledTimes(1));

    await act(async () => {
      notifyConnectorsChanged();
    });
    expect(home.getHomeAttention).toHaveBeenCalledTimes(2);

    unmount();
    notifyConnectorsChanged();
    expect(home.getHomeAttention).toHaveBeenCalledTimes(2);
  });
});
