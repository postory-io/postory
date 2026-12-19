/** The archive offer: the card lists the posts a typed archive
 * names, "Archive N posts" sends the offer's id, Cancel dismisses it, and a cancelled offer
 * reads so with no buttons. */
import { fireEvent, render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import type { StudioAccountRef } from "@/components/studio/workspace/types";
import type { ArchiveOffer, ArchiveOfferPost } from "@/types/session";

import { ArchiveOfferButton } from "./ArchiveOfferButton";

const ACCOUNTS: StudioAccountRef[] = [
  { id: "acc-x", platform: "x", platform_username: "me", platform_display_name: null, platform_avatar_url: null },
];

const entry = (over: Partial<ArchiveOfferPost>): ArchiveOfferPost => ({
  sessionPostId: null, postId: "d1", preview: "Coffee tips", connectionIds: ["acc-x"], status: "draft", at: null, ...over,
});

function mount(offer: ArchiveOffer | null) {
  const onArchive = vi.fn();
  const onDismiss = vi.fn();
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <ArchiveOfferButton offer={offer} accounts={ACCOUNTS} onArchive={onArchive} onDismiss={onDismiss} />
    </IntlProvider>,
  );
  return { onArchive, onDismiss };
}

describe("ArchiveOfferButton", () => {
  it("lists the offered posts and archives by the offer's id", () => {
    const offer: ArchiveOffer = {
      offerId: "o1", kind: "manage", dismissed: false,
      posts: [entry({}), entry({ postId: "d2", preview: "Tea notes", status: "scheduled", at: "2026-11-17T09:30:00Z" })],
    };
    const { onArchive, onDismiss } = mount(offer);

    expect(screen.getByText("Archive these 2 posts?")).toBeInTheDocument();
    const rows = screen.getAllByTestId("archive-offer-post");
    expect(rows[0].textContent).toContain("Coffee tips");
    expect(rows[1].textContent).toContain("Tea notes");
    expect(rows[1].textContent).toContain("X · Tue 9:30 AM");
    fireEvent.click(screen.getByRole("button", { name: "Archive 2 posts" }));
    expect(onArchive).toHaveBeenCalledWith("o1", "Archive 2 posts");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onDismiss).toHaveBeenCalledWith("o1");
  });

  it("names one post in the singular", () => {
    mount({ offerId: "o1", kind: "manage", dismissed: false, posts: [entry({})] });
    expect(screen.getByRole("button", { name: "Archive post" })).toBeInTheDocument();
  });

  it("reads cancelled with no buttons once dismissed", () => {
    mount({ offerId: "o1", kind: "manage", dismissed: true, posts: [entry({})] });
    expect(screen.getByTestId("archive-offer-dismissed").textContent).toBe("Cancelled — nothing was archived");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("renders nothing without an offer or with no posts left", () => {
    mount(null);
    mount({ offerId: "o1", kind: "create", dismissed: false, posts: [] });
    expect(screen.queryByTestId("archive-offer")).toBeNull();
  });
});
