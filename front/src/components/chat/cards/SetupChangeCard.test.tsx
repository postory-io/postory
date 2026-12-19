/** A post's accounts, versions or settings changed by a chat turn: the receipt the server sends
 * (`setup_change`) — one row per account and change, Undo (newest reply only, that card's change by its id)
 * and Show on card. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { transformActionCards, type BackendActionCard } from "@/services/actionCards";
import type { StudioAccountRef } from "@/components/studio/workspace/types";
import type { ActionCard } from "@/types/session";

import { SetupChangeCard } from "./SetupChangeCard";

afterEach(cleanup);

const accounts: StudioAccountRef[] = [
  { id: "x1", platform: "x", platform_username: "me_x", platform_display_name: null, platform_avatar_url: null },
  { id: "th1", platform: "threads", platform_username: "me_th", platform_display_name: null, platform_avatar_url: null },
];

function card(extra: Partial<BackendActionCard> = {}): ActionCard {
  return transformActionCards([{
    kind: "setup_change", session_post_id: "p2", offer_id: "c1", ...extra,
    setup_changes: [
      { connection_id: "th1", change: "removed", cancelled_at: null },
      { connection_id: "x1", change: "own_text" },
      { connection_id: "x1", change: "settings", keys: ["made_up_key"] },
    ],
    card_focus: { post_id: "p2", account_id: "x1", panel: "settings" },
  } as BackendActionCard])![0];
}

function mount(c: ActionCard, props: { onUndo?: () => void; onShow?: () => void } = {}) {
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <SetupChangeCard card={c} accounts={accounts} postIds={["p1", "p2"]} onUndo={props.onUndo} onShow={props.onShow} />
    </IntlProvider>,
  );
}

describe("SetupChangeCard", () => {
  it("names the post and each account's change; Undo and Show on card send its card", () => {
    const c = card();
    expect(c.cardFocus).toEqual({ postId: "p2", accountId: "x1", panel: "settings" });
    const onUndo = vi.fn();
    const onShow = vi.fn();
    mount(c, { onUndo, onShow });
    expect(screen.getByText("Post 2 updated")).toBeTruthy();
    expect(screen.getByText("Taken off")).toBeTruthy();
    expect(screen.getByText("Own text")).toBeTruthy();
    expect(screen.getByText("Settings: made up key")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(onUndo).toHaveBeenCalledWith(c);
    fireEvent.click(screen.getByRole("button", { name: /Show on card/ }));
    expect(onShow).toHaveBeenCalledWith(c);
  });

  it("an undone card says so with what did not come back, and offers no Undo", () => {
    const c = card({ undone: true, undo_note: "I couldn't queue post 2 on X again — queue it from its card." });
    expect(c.undone).toBe(true);
    mount(c, { onUndo: vi.fn() });
    expect(screen.getByText("Undone")).toBeTruthy();
    expect(screen.getByText(/couldn't queue post 2/)).toBeTruthy();
    expect(screen.queryByText("Own text")).toBeNull();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("a card with no id of its own (from before) has no Undo: it never sends the chat's undo", () => {
    mount(card({ offer_id: null }), { onUndo: vi.fn() });
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("has no Undo on a past reply", () => {
    mount(card(), { onShow: vi.fn() });
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });
});
