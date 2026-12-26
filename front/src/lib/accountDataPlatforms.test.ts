import { describe, expect, it } from "vitest";

import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";

import {
  accountDataStreams,
  canRetryAnalysis,
  dataPlatformName,
  hasAccountData,
  summaryStreams,
} from "./accountDataPlatforms";

describe("account data platform gate", () => {
  it("opens the archive to every network whose catalog entry has it", () => {
    expect(["x", "threads", "bluesky"].every(hasAccountData)).toBe(true);
    expect(hasAccountData("linkedin")).toBe(false);
    expect(hasAccountData(undefined)).toBe(false);
  });

  it("follows the catalog, not a list: a network gains or loses its archive there", () => {
    const catalog = networksCatalog();
    const threads = catalog.networks.find((n) => n.platform === "threads")!;
    catalog.networks.push({ ...structuredClone(threads), platform: "instagram", name: "Instagram" });
    catalog.networks.find((n) => n.platform === "bluesky")!.capabilities.archive = "unsupported";
    setNetworksCatalog(catalog);
    expect(hasAccountData("instagram")).toBe(true);
    expect(dataPlatformName("instagram")).toBe("Instagram");
    expect(hasAccountData("bluesky")).toBe(false);
  });

  it("offers nothing before the catalog has loaded", () => {
    setNetworksCatalog(null);
    expect(hasAccountData("x")).toBe(false);
  });

  it("retries an analysis only where one runs, whatever archive the catalog gives", () => {
    expect(["x", "threads", "bluesky"].every(canRetryAnalysis)).toBe(true);
    for (const platform of ["instagram", "facebook", "pinterest", "tiktok", "linkedin", undefined]) {
      expect(canRetryAnalysis(platform)).toBe(false);
    }
  });

  it("offers every archive platform the same three streams, and no follow graph", () => {
    for (const platform of ["x", "threads", "bluesky"]) {
      expect(accountDataStreams(platform)).toEqual([
        "posts",
        "replies",
        "received_replies",
      ]);
    }
    expect(accountDataStreams("linkedin")).toEqual([]);
  });

  it("takes the summary's streams in display order, all three without them", () => {
    expect(
      summaryStreams({ streams: ["received_replies", "replies", "posts"] }),
    ).toEqual(["posts", "replies", "received_replies"]);
    expect(summaryStreams({})).toHaveLength(3);
  });

  it("names the network", () => {
    expect(dataPlatformName("bluesky")).toBe("Bluesky");
    expect(dataPlatformName("threads")).toBe("Threads");
    expect(dataPlatformName(undefined)).toBe("X");
  });
});
