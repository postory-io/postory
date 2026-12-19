#!/usr/bin/env node
/**
 * BLOCKING CI check: every public page serves exactly one `<h1>`, inside `<main>`,
 * in the RAW server-rendered HTML.
 *
 * The rule and the reason it has to read raw bytes live
 * in `scripts/lib/rawHtmlH1.mjs`; the short version is that every heading
 * assertion we had read the hydrated DOM, so — a page whose only `<h1>`
 * was streamed into a trailing `<div hidden id="S:N">` after `</main>` — shipped
 * green.
 *
 * NO JAVASCRIPT IS EXECUTED. Plain `fetch`, response body, regex. That is the
 * point: it reads what Bing's raw fetch and every non-executing crawler gets.
 *
 * THE PAGE LIST CANNOT ROT. Routes come from `src/app/(cloud)/sitemap.ts` — the served
 * `/sitemap.xml` when the server offers one, cross-checked against the code
 * constants read out of the source (`PAGE_LAST_MODIFIED`,
 * `INDEXED_FEATURE_SLUGS`, `ALTERNATIVE_SLUGS`). A route added to the sitemap and
 * not to this check is impossible; a route this check can no longer resolve is a
 * hard failure, not a quietly shorter sweep.
 *
 * USAGE (from `front/`):
 *   node scripts/check-h1-in-main.mjs --start            # boot `next dev` itself, sweep, shut down (CI)
 *   node scripts/check-h1-in-main.mjs                    # sweep a server already on :5550
 *   node scripts/check-h1-in-main.mjs --base http://localhost:5560
 *   node scripts/check-h1-in-main.mjs --blog-sample 5    # widen the DB-derived sample
 *
 * Exit code 0 = every page passed. 1 = at least one page failed, or the page
 * list could not be resolved.
 */
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { createServer } from "node:net";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import {
  checkH1InMain,
  parseSitemapLocs,
  pathOfLoc,
  publicRoutesFromSitemapSource,
} from "./lib/rawHtmlH1.mjs";

const FRONT_DIR = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SITEMAP_SOURCE = join(FRONT_DIR, "src/app/(cloud)/sitemap.ts");

const FETCH_TIMEOUT_MS = 30_000;
const BOOT_TIMEOUT_MS = 240_000;
/** How long `next dev` gets to honour SIGTERM before it is SIGKILLed. */
const SHUTDOWN_GRACE_MS = 2_000;
/** Concurrency. Low on purpose: in `--start` mode each first hit pays a Turbopack compile. */
const LANES = 4;

/* ------------------------------------------------------------------ *
 * Arguments
 * ------------------------------------------------------------------ */

function parseArgs(argv) {
  const args = { base: null, start: false, blogSample: 2 };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--start") args.start = true;
    else if (arg === "--base") args.base = argv[++i];
    else if (arg.startsWith("--base=")) args.base = arg.slice("--base=".length);
    else if (arg === "--blog-sample") args.blogSample = Number(argv[++i]);
    else if (arg.startsWith("--blog-sample=")) args.blogSample = Number(arg.split("=")[1]);
    else throw new Error(`unknown argument: ${arg}`);
  }
  if (!Number.isInteger(args.blogSample) || args.blogSample < 0) {
    throw new Error("--blog-sample takes a non-negative integer");
  }
  return args;
}

/* ------------------------------------------------------------------ *
 * The server
 * ------------------------------------------------------------------ */

/**
 * A port the OS says is free, rather than a hard-coded one.
 *
 * `--start` boots a second server next to whatever is already running: on a
 * dev box :5550 is taken, and on a runner that hosts more than one job at a
 * time two concurrent sweeps on a fixed port would fight over it — the loser
 * either binds nothing or, worse, sweeps the other job's server. Asking for
 * port 0 and reading back what was assigned removes the collision.
 */
function freePort() {
  return new Promise((resolvePort, reject) => {
    const probe = createServer();
    probe.once("error", reject);
    probe.listen(0, "127.0.0.1", () => {
      const { port } = probe.address();
      probe.close(() => resolvePort(port));
    });
  });
}

/**
 * `next dev`, not `next build && next start`.
 *
 * A production build would be closer to what ships, but it prerenders — and in
 * CI there is no backend, so a build-time fetch failure on a page that degrades
 * perfectly well at request time would turn this check into a build gate for
 * something it is not measuring. Dev renders on demand and every public page
 * already tolerates an unreachable API (they all try/catch and fall back).
 *
 * What this check measures — where `<h1>` lands relative to `<main>` in the SSR
 * stream — is a property of the component tree and of React's Suspense
 * streaming, both identical in dev and prod. Reproduced in both.
 */
function startDevServer(port) {
  const child = spawn(
    process.execPath,
    [join(FRONT_DIR, "node_modules/next/dist/bin/next"), "dev", "--turbopack", "-p", String(port)],
    {
      cwd: FRONT_DIR,
      stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env, NEXT_TELEMETRY_DISABLED: "1", NODE_ENV: "development" },
    },
  );
  const log = [];
  const keep = (chunk) => {
    log.push(String(chunk));
    if (log.length > 200) log.shift();
  };
  child.stdout.on("data", keep);
  child.stderr.on("data", keep);
  return { child, log };
}

async function waitForServer(base, deadlineMs, serverLog) {
  const until = Date.now() + deadlineMs;
  let lastError = "not started";
  while (Date.now() < until) {
    try {
      const res = await fetch(base + "/", { signal: AbortSignal.timeout(20_000) });
      if (res.ok) return;
      lastError = `HTTP ${res.status}`;
    } catch (err) {
      lastError = String(err.message ?? err);
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error(
    `${base} never answered 200 within ${deadlineMs / 1000}s (last: ${lastError})\n` +
      (serverLog ? serverLog.join("").slice(-4000) : ""),
  );
}

/**
 * Stop the server we started, and never let it hold the process open.
 *
 * The child was spawned with piped stdio and both streams carry live `data`
 * listeners, so a `next dev` (or a Turbopack worker) that ignores SIGTERM keeps
 * this process's event loop from draining — the CI step would then sit until
 * the job's 25-minute ceiling instead of reporting the result it already has.
 * SIGTERM first so it can flush, SIGKILL if it is still alive after the grace
 * window; the caller exits explicitly straight after either way.
 */
async function stopDevServer(server) {
  server.child.kill("SIGTERM");
  await new Promise((done) => {
    const timer = setTimeout(done, SHUTDOWN_GRACE_MS);
    server.child.once("exit", () => {
      clearTimeout(timer);
      done();
    });
  });
  if (server.child.exitCode === null && server.child.signalCode === null) {
    server.child.kill("SIGKILL");
  }
}

/* ------------------------------------------------------------------ *
 * The page list
 * ------------------------------------------------------------------ */

const FROM_DB = /^\/blog\/(?!$)/;

/**
 * Every public path to sweep, plus how it was resolved.
 *
 * The served sitemap is preferred because it is `sitemap.ts` actually executed —
 * one step closer to what Google is told to crawl than reading the constants. It
 * is then cross-checked: every code-derived route MUST appear in it, or the
 * check fails rather than sweeping a shorter list.
 */
async function resolvePaths(base, blogSample) {
  const required = publicRoutesFromSitemapSource(readFileSync(SITEMAP_SOURCE, "utf8"));

  let served = null;
  try {
    const res = await fetch(base + "/sitemap.xml", { signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) });
    if (res.ok) served = parseSitemapLocs(await res.text()).map((loc) => pathOfLoc(loc));
  } catch {
    served = null;
  }

  if (served === null || served.length === 0) {
    throw new Error(
      `${base}/sitemap.xml did not answer with any <loc>. The public page list is derived from it ` +
        "(cross-checked against src/app/(cloud)/sitemap.ts), so the sweep cannot run without it.",
    );
  }

  const servedSet = new Set(served);
  const missing = required.filter((path) => !servedSet.has(path));
  if (missing.length > 0) {
    throw new Error(
      "src/app/(cloud)/sitemap.ts declares public routes the served sitemap does not advertise, so the " +
        "sweep would silently skip them:\n  " +
        missing.join("\n  ") +
        "\nEither the sitemap render is broken or scripts/lib/rawHtmlH1.mjs needs updating.",
    );
  }

  // DB-derived URLs exist only at runtime and are all one template each, so a
  // sample covers them. In CI there is no backend and this set is empty; against
  // a full stack it picks up real articles and tag pages. Sorted first, so the
  // sample is the same two pages on every run rather than whatever the DB
  // happened to order first.
  const fromCode = served.filter((path) => !FROM_DB.test(path)).sort();
  const articles = served.filter((p) => FROM_DB.test(p) && !p.startsWith("/blog/tag/")).sort();
  const tags = served.filter((p) => p.startsWith("/blog/tag/")).sort();

  return {
    paths: [
      ...new Set([
        ...fromCode,
        ...articles.slice(0, blogSample),
        ...tags.slice(0, Math.min(1, blogSample)),
      ]),
    ],
    counts: { fromCode: fromCode.length, articles: articles.length, tags: tags.length },
  };
}

/* ------------------------------------------------------------------ *
 * The sweep
 * ------------------------------------------------------------------ */

/**
 * One page, with ONE retry of a TRANSPORT failure — the same shape as
 * `rendered_dom_check.mjs`'s `fetchServed`, the instrument this check has to
 * agree with.
 *
 * A blocking gate that goes red on a dropped socket teaches people to ignore
 * it, and in `--start` mode the first hit of every route pays a cold Turbopack
 * compile, so the 30s abort is a real hazard rather than a theoretical one. The
 * retry covers exactly that: a connection reset, an abort, a body read that
 * died mid-stream.
 *
 * An HTTP status is NEVER retried. A non-200 is a real answer from a real
 * server about a URL the sitemap advertises, and it stays a failure.
 */
async function fetchPage(url) {
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const res = await fetch(url, {
        headers: { "user-agent": "PostoryCiH1Check/1.0" },
        signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
      });
      return { res, html: await res.text() };
    } catch (err) {
      if (attempt) throw err;
    }
  }
}

async function sweep(base, paths) {
  const results = [];
  const queue = [...paths];
  const lane = async () => {
    for (let path = queue.shift(); path !== undefined; path = queue.shift()) {
      try {
        const { res, html } = await fetchPage(base + path);
        const reading = checkH1InMain(html);
        results.push({
          path,
          status: res.status,
          ...reading,
          // A non-200 is its own failure: the sitemap advertises this URL.
          ok: res.status === 200 && reading.ok,
          reason: res.status === 200 ? reading.reason : `HTTP ${res.status}`,
        });
      } catch (err) {
        results.push({
          path,
          status: 0,
          hasMain: false,
          h1Count: 0,
          h1InMain: 0,
          ok: false,
          reason: `request failed: ${String(err.message ?? err)}`,
        });
      }
    }
  };
  await Promise.all(Array.from({ length: LANES }, lane));
  return results.sort((a, b) => a.path.localeCompare(b.path));
}

/* ------------------------------------------------------------------ *
 * Main
 * ------------------------------------------------------------------ */

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const port = args.start ? await freePort() : 5550;
  const base = (args.base ?? `http://127.0.0.1:${port}`).replace(/\/$/, "");

  let server = null;
  try {
    if (args.start) {
      server = startDevServer(port);
      await waitForServer(base, BOOT_TIMEOUT_MS, server.log);
    } else {
      await waitForServer(base, 15_000, null);
    }

    const { paths, counts } = await resolvePaths(base, args.blogSample);
    console.log(
      `raw-HTML <h1>-in-<main> check — ${paths.length} pages at ${base}\n` +
        `  code-derived: ${counts.fromCode} · blog articles available: ${counts.articles} ` +
        `(sampling ${Math.min(counts.articles, args.blogSample)}) · tag pages available: ${counts.tags}`,
    );

    const results = await sweep(base, paths);
    for (const r of results) {
      const mark = r.ok ? "ok  " : "FAIL";
      console.log(`  ${mark} ${r.path}  [h1=${r.h1Count} in-main=${r.h1InMain}]`);
    }

    const failed = results.filter((r) => !r.ok);
    if (failed.length > 0) {
      console.error(`\n${failed.length} of ${results.length} public pages failed:\n`);
      for (const r of failed) console.error(`  ${r.path} — ${r.reason}\n`);
      process.exitCode = 1;
      return;
    }
    console.log(`\nAll ${results.length} public pages serve exactly one <h1>, inside <main>.`);
  } catch (err) {
    console.error(`\ncheck-h1-in-main: ${String(err.message ?? err)}`);
    process.exitCode = 1;
  } finally {
    if (server) await stopDevServer(server);
    // Explicit: the verdict is decided and nothing is buffered by here, so do
    // not depend on the event loop draining to end the process.
    process.exit(process.exitCode ?? 0);
  }
}

await main();
