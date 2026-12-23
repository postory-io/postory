import { describe, expect, it } from "vitest";

import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";

import { accountLabel, atHandle, channelKindName, platformCanDeletePublished, platformHasStats, platformLabel, platformName, platformRank } from "./platformNames";

describe("atHandle", () => {
  it("prefixes one @, and falls back to the platform name", () => {
    expect(atHandle("@janet")).toBe("@janet");
    expect(atHandle(null, "bluesky")).toBe("Bluesky");
  });

  it("names a Page or a member bare, by the catalog's handle_prefix", () => {
    setNetworksCatalog(networksCatalog());
    expect(atHandle("Reverie.studio", "facebook")).toBe("Reverie.studio");
    expect(atHandle("Janet P", "linkedin")).toBe("Janet P");
    expect(atHandle("janetroe", "instagram")).toBe("@janetroe");
    expect(atHandle("me", "twitter")).toBe("@me");
  });

  it("takes the prefix a public answer carries, where no catalog is loaded", () => {
    setNetworksCatalog(null);
    expect(atHandle("Janet P", "linkedin", null, "")).toBe("Janet P");
    expect(atHandle("me", "x", null, "@")).toBe("@me");
  });

  it("names an account with no handle by its name (a Telegram chat), a handle still first", () => {
    expect(atHandle(null, "telegram", "Postory T043 group")).toBe("Postory T043 group");
    expect(atHandle("", "telegram", "  ")).toBe("Telegram");
    expect(atHandle("news", "telegram", "News")).toBe("@news");
    expect(accountLabel({ platform: "mastodon", platform_username: "me@mastodon.social", platform_display_name: "Me" }))
      .toBe("@me@mastodon.social");
    expect(accountLabel({ platform: "telegram", platform_username: null, platform_display_name: "Chat" })).toBe("Chat");
  });
});

describe("platformName / platformLabel", () => {
  it("names X bare in a sentence and X/Twitter standing alone", () => {
    expect(platformName("x")).toBe("X");
    expect(platformLabel("x")).toBe("X/Twitter");
    expect(platformLabel("threads")).toBe("Threads");
    expect(platformLabel("linkedin")).toBe("LinkedIn Personal");
    expect(platformName(null)).toBe("");
  });

  it("names every network of the catalog, and an unknown one by its id", () => {
    expect(platformName("instagram")).toBe("Instagram");
    // In a sentence the network's name; beside an account the channel's kind.
    expect(platformName("linkedin")).toBe("LinkedIn");
    expect(channelKindName("linkedin")).toBe("LinkedIn Personal");
    expect(channelKindName("x")).toBe("X");
    expect(channelKindName(null, "account")).toBe("account");
    expect(platformName("tiktok")).toBe("TikTok");
    expect(platformName("twitter")).toBe("X");
    expect(platformName("myspace")).toBe("myspace");
    expect(platformName(null, "account")).toBe("account");
  });

  it("offers delete and stats where the network catalog's capabilities say", () => {
    expect(["x", "threads", "bluesky", "instagram", "facebook", "pinterest", "tiktok", "twitter"].every(platformHasStats)).toBe(true);
    expect(["myspace", null].some(platformHasStats)).toBe(false);
    // LinkedIn Personal: a published copy can be deleted, but it has no stats.
    expect(platformHasStats("linkedin")).toBe(false);
    expect(platformCanDeletePublished("linkedin")).toBe(true);
    expect(["x", "threads", "bluesky", "instagram", "facebook"].every(platformCanDeletePublished)).toBe(true);
    expect(["youtube", "tiktok", null].some(platformCanDeletePublished)).toBe(false);
  });
});

describe("platformRank", () => {
  it("orders live networks by provider priority, including aliases and new networks", () => {
    const catalog = networksCatalog();
    const x = catalog.networks.find((n) => n.platform === "x")!;
    catalog.networks.push({ ...x, platform: "new-network", order: x.order - 1 });
    setNetworksCatalog(catalog);
    expect(platformRank("new-network")).toBeLessThan(platformRank("x"));
    expect(platformRank("twitter")).toBe(platformRank("x"));
    expect(platformRank("x-premium")).toBe(platformRank("x"));
    expect(platformRank("x")).toBeLessThan(platformRank("linkedin"));
    expect(platformRank("linkedin")).toBeLessThan(platformRank("youtube"));
    expect(platformRank("youtube")).toBeLessThan(platformRank("mastodon"));
    setNetworksCatalog(null);
    expect(platformRank("twitter")).toBeLessThan(platformRank("linkedin"));
    expect(platformRank("youtube")).toBeLessThan(platformRank("unknown-history"));
  });
});
