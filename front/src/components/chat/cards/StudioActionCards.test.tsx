/** A Studio reply's action cards: receipts with Cancel (one naming its post a
 * compact post card with where it stands), the Plan tab line and a pace
 * refusal's "Schedule at …" — read from the session payload's `cards`, never from the
 * reply's words. */
import { fireEvent, render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { transformActionCards } from "@/services/actionCards";
import type { StudioAccountRef } from "@/components/studio/workspace/types";
import type { ActionCard } from "@/types/session";

import { StudioActionCards } from "./StudioActionCards";

const ACCOUNTS: StudioAccountRef[] = [
  { id: "acc-x", platform: "x", platform_username: "me", platform_display_name: null, platform_avatar_url: null },
  { id: "acc-bsky", platform: "bluesky", platform_username: "me.bsky.social", platform_display_name: null, platform_avatar_url: null },
];

const card = (over: Partial<ActionCard>): ActionCard => ({
  kind: "receipt", action: null, code: null, postId: "d1", sessionPostId: "p1", scheduledPostIds: [],
  connectionIds: ["acc-x"], at: null, nextAllowedAt: null, focus: null, rangeFrom: null, rangeTo: null,
  issues: [], prompt: null, ...over,
});

function mount(cards: ActionCard[], { latest = true, cancelled = new Set<string>(), scheduledAt = new Map<string, string>() } = {}) {
  const handlers = {
    onOpenReceipt: vi.fn(), onOpenPlan: vi.fn(), onCancel: vi.fn(), onScheduleAt: vi.fn(),
  };
  const imageOffers = { generate: vi.fn(async () => {}) };
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <StudioActionCards cards={cards} accounts={ACCOUNTS} latest={latest} cancelled={cancelled} scheduledAt={scheduledAt} {...handlers} imageOffers={imageOffers} postIds={["p1"]} />
    </IntlProvider>,
  );
  return { ...handlers, imageOffers };
}

describe("StudioActionCards", () => {
  it("shows a queued receipt with its time, networks and a Cancel that names its deliveries", () => {
    const queued = card({ action: "queued", at: "2026-11-17T09:30:00Z", scheduledPostIds: ["s1", "s2"], connectionIds: ["acc-x", "acc-bsky"] });
    const handlers = mount([queued]);

    expect(screen.getByTestId("action-receipt").textContent).toContain("Queued · Tue 9:30 AM · X, Bluesky");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(handlers.onCancel).toHaveBeenCalledWith(queued);
    fireEvent.click(screen.getByRole("button", { name: /Queued.*Show in the work panel/ }));
    expect(handlers.onOpenReceipt).toHaveBeenCalledWith(queued);
  });

  it("drops Cancel once cancelled from here, and never offers it for a saved draft", () => {
    mount([card({ action: "scheduled", at: "2026-11-17T09:30:00Z", scheduledPostIds: ["s1"] }), card({ action: "draft_saved" })],
      { cancelled: new Set(["s1"]) });
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    expect(screen.getAllByTestId("action-receipt")).toHaveLength(2);
  });

  it("opens the Plan tab from a calendar card", () => {
    const plan = card({ kind: "plan", focus: "calendar", rangeFrom: "2026-11-16T00:00:00Z", rangeTo: "2026-11-23T00:00:00Z" });
    const handlers = mount([plan]);
    const line = screen.getByTestId("action-plan-card");
    fireEvent.click(line.querySelector("button")!);
    expect(handlers.onOpenPlan).toHaveBeenCalledWith(plan);
  });

  it("offers the next allowed time on a pace refusal", () => {
    const refused = card({ kind: "failure", code: "posting_too_often", nextAllowedAt: "2026-11-17T09:40:00Z" });
    const handlers = mount([refused]);
    expect(screen.getByTestId("action-failure-card").textContent).toContain("Too close to another post · X");
    fireEvent.click(screen.getByRole("button", { name: "Schedule at Tue 9:40 AM" }));
    expect(handlers.onScheduleAt).toHaveBeenCalledWith(refused);
  });

  it("hides Schedule at once it was used from here — that account's only", () => {
    const x = card({ kind: "failure", code: "posting_too_often", nextAllowedAt: "2026-11-17T09:40:00Z" });
    const bsky = card({ kind: "failure", code: "posting_too_often", nextAllowedAt: "2026-11-17T09:50:00Z", connectionIds: ["acc-bsky"] });
    mount([x, bsky], { cancelled: new Set(["null:d1:acc-x"]) });
    expect(screen.getAllByRole("button", { name: /Schedule at/ })).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Schedule at Tue 9:50 AM" })).toBeTruthy();
  });

  it("confirms on that account's line the time a refusal's Schedule at gave it", () => {
    const x = card({ kind: "failure", code: "posting_too_often", nextAllowedAt: "2026-11-17T09:40:00Z" });
    const bsky = card({ kind: "failure", code: "posting_too_often", nextAllowedAt: "2026-11-17T09:50:00Z", connectionIds: ["acc-bsky"] });
    mount([x, bsky], { cancelled: new Set(["null:d1:acc-x"]), scheduledAt: new Map([["null:d1:acc-x", "2026-11-17T09:40:00Z"]]) });
    expect(screen.getByTestId("action-receipt").textContent).toContain("Scheduled · Tue 9:40 AM · X");
    expect(screen.getByRole("button", { name: "Schedule at Tue 9:50 AM" })).toBeTruthy();
  });

  it("names each account's own time once one moved apart, and cancels only what still stands", () => {
    const partial = card({
      action: "queued", at: "2026-11-17T09:30:00Z", scheduledPostIds: ["s1", "s2"], connectionIds: ["acc-x", "acc-bsky"],
      standingIds: ["s1"],
      currentTimes: [{ connectionId: "acc-x", at: "2026-11-17T09:30:00Z" }, { connectionId: "acc-bsky", at: "2026-11-18T12:00:00Z" }],
    });
    const allMoved = card({ action: "queued", at: "2026-11-17T09:30:00Z", scheduledPostIds: ["s3"], standingIds: [], current: "moved", currentAt: "2026-11-18T12:00:00Z" });
    const handlers = mount([partial, allMoved]);
    const [first, second] = screen.getAllByTestId("action-receipt");
    expect(first.textContent).toContain("Queued · X Tue 9:30 AM · Bluesky Wed 12:00 PM");
    expect(second.textContent).toContain("Moved · Wed 12:00 PM · X");
    const cancels = screen.getAllByRole("button", { name: "Cancel" });
    expect(cancels).toHaveLength(1);
    fireEvent.click(cancels[0]);
    expect(handlers.onCancel).toHaveBeenCalledWith(partial);
  });

  it("names an account cancelled since and keeps the other scheduled with its Cancel (R-receipt)", () => {
    const partial = card({
      action: "scheduled", at: "2026-11-17T09:00:00Z", scheduledPostIds: ["s1", "s2"], connectionIds: ["acc-x", "acc-bsky"],
      standingIds: ["s2"], currentConnectionIds: ["acc-bsky"],
      currentTimes: [{ connectionId: "acc-bsky", at: "2026-11-17T09:00:00Z" }],
      settledAccounts: [{ connectionId: "acc-x", status: "cancelled" }],
    });
    const handlers = mount([partial]);
    expect(screen.getByTestId("action-receipt").textContent).toContain("Scheduled · Tue 9:00 AM · Bluesky · Cancelled on X");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(handlers.onCancel).toHaveBeenCalledWith(partial);
  });

  it("shows a receipt settled since as it is now, muted, with no Cancel; a moved one keeps it", () => {
    mount([
      card({ action: "queued", at: "2026-11-17T09:30:00Z", scheduledPostIds: ["s1"], current: "cancelled" }),
      card({ action: "scheduled", at: "2026-11-17T09:30:00Z", scheduledPostIds: ["s2"], current: "moved", currentAt: "2026-11-18T12:00:00Z" }),
    ]);
    const [cancelled, moved] = screen.getAllByTestId("action-receipt");
    expect(cancelled.textContent).toContain("Cancelled");
    expect(cancelled.textContent).not.toContain("Cancel·");
    expect(moved.textContent).toContain("Moved · Wed 12:00 PM");
    expect(screen.getAllByRole("button", { name: "Cancel" })).toHaveLength(1);
  });

  it("shows a receipt naming its post as a compact post card with where it stands now", () => {
    const moved = card({
      action: "moved", at: "2026-11-17T09:30:00Z", scheduledPostIds: ["s1"], preview: "Coffee tips", status: "scheduled",
    });
    const handlers = mount([moved, card({ action: "restored", postId: "d2", sessionPostId: null, preview: "Tea notes", status: "draft" })]);

    const [first, second] = screen.getAllByTestId("action-post-card");
    expect(first.textContent).toContain("Coffee tips");
    expect(first.textContent).toContain("Scheduled");
    expect(first.textContent).toContain("Moved · Tue 9:30 AM · X");
    expect(second.textContent).toContain("Tea notes");
    expect(second.textContent).toContain("Restored to drafts");
    expect(second.textContent).toContain("Draft");
    fireEvent.click(screen.getByText("Coffee tips"));
    expect(handlers.onOpenReceipt).toHaveBeenCalledWith(moved);
  });

  it("labels a restore that scheduled the post again as scheduled, not as a draft", () => {
    // A post the chat's archive offer archived comes back with its publish re-armed.
    mount([card({ action: "restored", at: "2026-11-29T15:24:00Z", scheduledPostIds: ["s1"], preview: "Tea notes", status: "scheduled" })]);
    const post = screen.getByTestId("action-post-card");
    expect(post.textContent).toContain("Restored and scheduled · Sun 3:24 PM · X");
    expect(post.textContent).not.toContain("Restored to drafts");
  });

  it("says a never-saved chat card came back to the chat, with no draft badge", () => {
    // A board card archived with no draft is restored by words onto the board alone.
    mount([card({ action: "restored", postId: null, sessionPostId: "p1", preview: "Rose pruning", status: null })]);
    const post = screen.getByTestId("action-post-card");
    expect(post.textContent).toContain("Restored to this chat");
    expect(post.textContent).not.toContain("Restored to drafts");
    expect(screen.queryByTestId("action-post-status")).toBeNull();
  });

  it("drops the post card's status once the post changed since (the line says where it is)", () => {
    mount([card({ action: "queued", at: "2026-11-17T09:30:00Z", scheduledPostIds: ["s1"], preview: "Coffee", status: "scheduled", current: "published" })]);
    expect(screen.queryByTestId("action-post-status")).toBeNull();
  });
});

describe("StudioActionCards image offer", () => {
  const offer = card({ kind: "image_offer", postId: null, sessionPostId: "p1", connectionIds: [], prompt: "A desk at dawn" });

  it("an older card (no model or price) shows its idea for post 1 and offers Options… — nothing generated from here", async () => {
    const handlers = mount([offer]);
    expect(screen.getByTestId("image-offer-prompt").textContent).toBe("A desk at dawn");
    expect(screen.getByTestId("image-offer-where").textContent).toBe("For post 1");
    expect(screen.queryByTestId("image-offer-generate")).toBeNull();
    // Options… is the image settings on the card, never a dialog of its own.
    fireEvent.click(screen.getByRole("button", { name: "Options…" }));
    expect(await screen.findByTestId("image-offer-settings")).toBeInTheDocument();
    expect(screen.queryByTestId("ai-image-dialog")).toBeNull();
    expect(handlers.imageOffers.generate).not.toHaveBeenCalled();
  });

  it("drops an image offer card with no prompt", () => {
    mount([offer, card({ kind: "image_offer", sessionPostId: null, prompt: null })]);
    expect(screen.getAllByTestId("action-image-offer")).toHaveLength(1);
  });
});

describe("transformActionCards", () => {
  it("maps the payload's snake_case and drops unknown kinds", () => {
    expect(transformActionCards([
      { kind: "receipt", action: "moved", post_id: "d1", scheduled_post_ids: ["s1"], connection_ids: ["acc-x"], at: "2026-11-17T09:30:00Z" },
      { kind: "bogus" as ActionCard["kind"] },
      { kind: "receipt", action: "restored", post_id: "d9", preview: "Tea notes", status: "draft" },
      { kind: "image_offer", session_post_id: "p1", prompt: "A desk at dawn" },
    ])).toEqual([
      card({ action: "moved", postId: "d1", sessionPostId: null, scheduledPostIds: ["s1"], at: "2026-11-17T09:30:00Z" }),
      card({ action: "restored", postId: "d9", sessionPostId: null, connectionIds: [], preview: "Tea notes", status: "draft" }),
      card({
        kind: "image_offer", postId: null, sessionPostId: "p1", connectionIds: [], prompt: "A desk at dawn",
        aspect: null, resolution: null, references: [], target: null, replaceMediaId: null, replacePlace: null,
      }),
    ]);
    expect(transformActionCards(null)).toBeUndefined();
  });
});
