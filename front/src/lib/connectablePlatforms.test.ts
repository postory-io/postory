import { describe, expect, it } from "vitest";

import { CONNECT_KEYS, connectKeyFor, connectKeyPlatform, connectsHere, offeredConnectKeys, offeredKeyFor } from "@/lib/connectablePlatforms";

const rows = (...platforms: string[]) => platforms.map((platform) => ({ platform }));

describe("offeredConnectKeys — the connect tiles a user's catalog opens", () => {
  it("a user whose catalog lists no Meta network sees none of the three Meta tiles", () => {
    expect(offeredConnectKeys(CONNECT_KEYS, rows("x", "threads", "bluesky", "linkedin"))).toEqual([
      "x",
      "threads",
      "bluesky",
      "linkedin",
    ]);
  });

  it("an admin or app reviewer (preview networks listed) sees Instagram's two ways and Facebook Page", () => {
    expect(
      offeredConnectKeys(CONNECT_KEYS, rows("x", "threads", "bluesky", "linkedin", "instagram", "facebook")),
    ).toEqual(["x", "threads", "bluesky", "linkedin", "instagram", "instagram_standalone", "facebook"]);
  });

  it("before the catalog loads, only the long-public networks: a preview tile never flashes", () => {
    expect(offeredConnectKeys(CONNECT_KEYS, null)).toEqual(["x", "threads", "bluesky", "linkedin"]);
  });

  it("Instagram login is the instagram network", () => {
    expect(connectKeyPlatform("instagram_standalone")).toBe("instagram");
    expect(offeredConnectKeys(CONNECT_KEYS, rows("instagram"))).toEqual(["instagram", "instagram_standalone"]);
  });

  it("a copy whose app has one way in offers that tile alone; the other only on the linked cloud", () => {
    const own = [{ platform: "instagram", auth_variants: ["instagram_login"] }];
    expect(offeredConnectKeys(CONNECT_KEYS, own)).toEqual(["instagram_standalone"]);
    expect(offeredKeyFor("instagram", ["x", "instagram_standalone"])).toBe("instagram_standalone");
    expect(offeredKeyFor("instagram", ["x"])).toBeNull();

    const linked = [{ ...own[0], connect_page: "https://postory.io/settings/channels" }];
    expect(offeredConnectKeys(CONNECT_KEYS, linked)).toEqual(["instagram", "instagram_standalone"]);
    expect([connectsHere("instagram", linked), connectsHere("instagram_standalone", linked)]).toEqual([false, true]);
  });
});

describe("connectKeyFor — the tile a reconnect opens", () => {
  it("reopens an Instagram row's own way in, and the network's tile otherwise", () => {
    expect(connectKeyFor("instagram", "instagram_login")).toBe("instagram_standalone");
    expect(connectKeyFor("instagram", "facebook_login")).toBe("instagram");
    expect(connectKeyFor("instagram", null)).toBe("instagram");
    expect(connectKeyFor("facebook", null)).toBe("facebook");
    expect(connectKeyFor("x")).toBe("x");
    expect(connectKeyFor("myspace")).toBeNull();
  });
});
