import { describe, expect, it } from "vitest";

import { CONNECT_KEYS, connectKeyFor, connectKeyPlatform, offeredConnectKeys } from "@/lib/connectablePlatforms";

describe("offeredConnectKeys — the connect tiles a user's catalog opens", () => {
  it("a user whose catalog lists no Meta network sees none of the three Meta tiles", () => {
    expect(offeredConnectKeys(CONNECT_KEYS, ["x", "threads", "bluesky", "linkedin"])).toEqual([
      "x",
      "threads",
      "bluesky",
      "linkedin",
    ]);
  });

  it("an admin or app reviewer (preview networks listed) sees Instagram's two ways and Facebook Page", () => {
    expect(
      offeredConnectKeys(CONNECT_KEYS, ["x", "threads", "bluesky", "linkedin", "instagram", "facebook"]),
    ).toEqual(["x", "threads", "bluesky", "linkedin", "instagram", "instagram_standalone", "facebook"]);
  });

  it("before the catalog loads, only the long-public networks: a preview tile never flashes", () => {
    expect(offeredConnectKeys(CONNECT_KEYS, null)).toEqual(["x", "threads", "bluesky", "linkedin"]);
  });

  it("Instagram login is the instagram network", () => {
    expect(connectKeyPlatform("instagram_standalone")).toBe("instagram");
    expect(offeredConnectKeys(CONNECT_KEYS, ["instagram"])).toEqual(["instagram", "instagram_standalone"]);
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
