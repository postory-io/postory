import { describe, expect, it } from "vitest";

import { devMediaImages } from "../../../dev-media-images";

describe("devMediaImages", () => {
  it("adds nothing in production", () => {
    expect(devMediaImages("production")).toEqual({ remotePatterns: [] });
  });

  it("allows the local MinIO media bucket and loopback upstreams in dev", () => {
    for (const env of ["development", "test", undefined]) {
      const cfg = devMediaImages(env);
      expect(cfg.dangerouslyAllowLocalIP).toBe(true);
      expect(cfg.remotePatterns).toEqual([
        { protocol: "http", hostname: "minio.dev.localhost", port: "9100", pathname: "/postory-media/**" },
      ]);
    }
  });
});
