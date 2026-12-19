/**
 * «What we store» names every profile count the channel's detail carries — the
 * same list the profile header shows (`profileCounts`), never a per-network
 * hard-code (S7-T1: Instagram listed only "Follower count").
 */
import { beforeEach, describe, expect, it } from "vitest";

import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";

import { renderWithProviders, screen } from "@/test/render";
import type { ConnectorDetailResponse } from "@/types/connector";

import { StoredDataNote } from "./StoredDataNote";

function chips(platform: string, profile_insights: ConnectorDetailResponse["profile_insights"]) {
  renderWithProviders(<StoredDataNote account={{ platform, profile_insights }} />);
  return screen.getAllByRole("listitem").map((li) => li.textContent);
}

/** A catalog with the networks in preview: Instagram and Facebook, and TikTok — posts read, no comments (`replies`). */
function catalog() {
  const out = networksCatalog();
  const threads = out.networks.find((network) => network.platform === "threads")!;
  out.networks.push({
    ...structuredClone(threads),
    platform: "tiktok",
    label: "TikTok",
    name: "TikTok",
    release: "preview",
    capabilities: { ...threads.capabilities, replies: "unsupported" },
  });
  return out;
}

describe("StoredDataNote", () => {
  beforeEach(() => setNetworksCatalog(catalog()));

  it("names no comments for TikTok, whose scopes read none", () => {
    expect(chips("tiktok", { followers_count: 5, following_count: 2, posts_count: 0 })).toEqual([
      "Posts from the last 90 days, with their numbers",
      "Follower count",
      "Following count",
      "Post count",
      "Writing profile",
    ]);
  });

  it("lists Instagram's following and post counts, which the refresh stores", () => {
    expect(chips("instagram", { followers_count: 120, following_count: 80, posts_count: 34 })).toEqual([
      "Posts from the last 90 days, with their numbers",
      "Comments under posts from the last 7 days",
      "Follower count",
      "Following count",
      "Post count",
      "Writing profile",
    ]);
  });

  it("lists only the follower count for a Page, whose other counts Meta does not give", () => {
    const list = chips("facebook", { followers_count: 6100, following_count: null, posts_count: null });
    expect(list).toContain("Follower count");
    expect(list).not.toContain("Following count");
    expect(list).not.toContain("Post count");
  });

  it("still names the follower count before any detail arrived", () => {
    expect(chips("x", null)).toContain("Follower count");
  });
});
