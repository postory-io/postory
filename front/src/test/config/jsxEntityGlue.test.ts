/**
 * The prod build's JSX entity-glue scan (scripts/check-jsx-entity-glue.mjs),
 * run here too so a hit fails the local suite, not only Dockerfile.prod: AGENT
 * The LinkedInFormatterClient.tsx passed qa locally, then stopped the 11-21
 * prod front build (fixed). Fix a hit with
 * `node scripts/check-jsx-entity-glue.mjs --fix`.
 */
import { spawnSync } from "node:child_process";
import { join } from "node:path";

import { expect, it } from "vitest";

const FRONT = join(__dirname, "..", "..", "..");

it("no multi-line JSX text with an entity loses its leading space", () => {
  const r = spawnSync(process.execPath, ["scripts/check-jsx-entity-glue.mjs"], {
    cwd: FRONT,
    encoding: "utf8",
  });
  expect(r.stdout + r.stderr).toContain("check-jsx-entity-glue: ok");
  expect(r.status).toBe(0);
}, 30000);
