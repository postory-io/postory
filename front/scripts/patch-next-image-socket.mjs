#!/usr/bin/env node
/**
 * BLOCKING prod-build patch: /_next/image must not hang a cache key forever
 * when the first requester hangs up.
 *
 * In next <16.4, `fetchInternalImage` (next/dist/server/image-optimizer.js)
 * builds its mocked request AND mocked response on the requester's real socket.
 * `send` (behind `serveStatic`) watches `res.socket` through `on-finished`. If
 * the requester disconnects while the source file is being read, it destroys
 * the file stream and never ends the mocked response, so `hasStreamed` never
 * settles. `ResponseCache` coalesces every later request for the same key
 * (url + width + quality + format) onto that one fetch, so the key is stuck
 * until the process restarts. nginx waits 60 s, tries the idle standby slot,
 * and the user gets a 502.
 *
 * Prod 2026-10-11: 7 keys
 * stuck on one container, among them the landing page's avatar
 * (loved_by_ava/janet_roe.jpg w=128 webp) and three blog covers. Over a
 * week the same keys showed up as repeated 499s and 502s.
 *
 * Next 16.4.0 fixed it upstream by giving the mocked response no socket. This
 * does the same on the installed version: one line after the mocks are built,
 * `mocked.res.socket = null`. The mocked request keeps the socket, so protocol
 * and remote-address detection still work.
 *
 * Remove this script (and its RUN line in Dockerfile.prod) once next >= 16.4.
 * From 16.4 on it only logs that it skipped. On an older next whose code no
 * longer matches, it fails the build: it must never pass silently over nothing.
 *
 * USAGE (from `front/`, before `next build`): node scripts/patch-next-image-socket.mjs [nextRoot]
 */
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

const nextRoot = resolve(process.argv[2] ?? join(process.cwd(), "node_modules/next"));
const MARKER = "/* postory: mocked res without the requester's socket */";
const FILES = ["dist/server/image-optimizer.js", "dist/esm/server/image-optimizer.js"];

const version = JSON.parse(readFileSync(join(nextRoot, "package.json"), "utf8")).version;
const [major, minor] = version.split(".").map(Number);
if (major > 16 || (major === 16 && minor >= 4)) {
  console.log(`patch-next-image-socket: next ${version} is fixed upstream, skipped (delete this script)`);
  process.exit(0);
}

let failed = false;
for (const rel of FILES) {
  const file = join(nextRoot, rel);
  if (!existsSync(file)) {
    console.error(`patch-next-image-socket: missing ${rel} (next ${version})`);
    failed = true;
    continue;
  }
  const src = readFileSync(file, "utf8");
  if (src.includes(MARKER)) {
    console.log(`patch-next-image-socket: ${rel} already patched`);
    continue;
  }
  const fn = src.indexOf("function fetchInternalImage(");
  const sock = fn < 0 ? -1 : src.indexOf("socket: _req.socket,", fn);
  const close = sock < 0 ? -1 : src.indexOf("});", sock);
  // The mocks call must sit right at the top of the function: anything else
  // means the code moved and this patch is no longer known to be right.
  if (fn < 0 || sock < 0 || close < 0 || sock - fn > 600 || close - sock > 120) {
    console.error(`patch-next-image-socket: fetchInternalImage in ${rel} no longer matches (next ${version})`);
    failed = true;
    continue;
  }
  const at = close + "});".length;
  writeFileSync(file, `${src.slice(0, at)}\n        ${MARKER} mocked.res.socket = null;${src.slice(at)}`);
  console.log(`patch-next-image-socket: patched ${rel} (next ${version})`);
}
process.exit(failed ? 1 : 0);
