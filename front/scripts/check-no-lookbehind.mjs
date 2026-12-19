#!/usr/bin/env node
/**
 * BLOCKING prod-build check: no shipped JavaScript contains a regex lookbehind.
 *
 * WebKit before Safari 16.4 cannot PARSE `(?<=…)` / `(?<!…)` — it reads `(?<`,
 * expects a capture-group name, finds `=`/`!`, and throws "Invalid regular
 * expression: invalid group specifier name". That is a parse error of the whole
 * chunk, not of one call: every module in it is gone for iOS 15 / 16.0–16.3,
 * and it reaches product analytics stackless, attributed to AnalyticsProvider.tsx.
 *
 * One can come in through our own code or a dependency bump (remark-gfm's
 * `mdast-util-gfm-autolink-literal` once held one): run it right after
 * `npm run build`, and a hit fails the build.
 *
 * NO REGEX PARSING, NO AST. A plain substring search over the minified output.
 * A false positive (the literal inside a string) fails loud and is cheap to
 * read; a false negative ships a dead chunk to every old iPhone.
 *
 * USAGE (from `front/`, after `next build`):
 *   node scripts/check-no-lookbehind.mjs
 *
 * Exit code 0 = no hit. 1 = at least one hit, or `.next/static` is missing
 * (a silent pass over nothing would make the guard meaningless).
 */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";

const STATIC_DIR = resolve(process.cwd(), ".next/static");
const NEEDLES = ["(?<=", "(?<!"];
/** Characters of context printed either side of a hit. */
const CONTEXT = 60;
/** Hits printed per file — a vendor chunk can carry dozens of the same pattern. */
const MAX_HITS_PER_FILE = 5;

function listJsFiles(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) out.push(...listJsFiles(path));
    else if (name.endsWith(".js")) out.push(path);
  }
  return out;
}

function findHits(source) {
  const hits = [];
  for (const needle of NEEDLES) {
    for (let at = source.indexOf(needle); at !== -1; at = source.indexOf(needle, at + 1)) {
      hits.push(at);
    }
  }
  return hits.sort((a, b) => a - b);
}

function excerpt(source, at) {
  const start = Math.max(0, at - CONTEXT);
  const end = Math.min(source.length, at + CONTEXT);
  const text = source.slice(start, end).replace(/\s+/g, " ");
  return `${start > 0 ? "…" : ""}${text}${end < source.length ? "…" : ""}`;
}

function main() {
  if (!existsSync(STATIC_DIR)) {
    console.error(
      `check-no-lookbehind: ${STATIC_DIR} does not exist. Run it from front/ after \`next build\` — ` +
        "passing over nothing would prove nothing.",
    );
    return 1;
  }

  const files = listJsFiles(STATIC_DIR);
  if (files.length === 0) {
    console.error(`check-no-lookbehind: no .js files under ${STATIC_DIR} — the build output is not there.`);
    return 1;
  }

  const offenders = [];
  for (const file of files) {
    const source = readFileSync(file, "utf8");
    const hits = findHits(source);
    if (hits.length > 0) offenders.push({ file, source, hits });
  }

  if (offenders.length === 0) {
    console.log(`check-no-lookbehind: ok (${files.length} files)`);
    return 0;
  }

  console.error(
    `check-no-lookbehind: ${offenders.length} of ${files.length} shipped JS files contain a regex lookbehind:\n`,
  );
  for (const { file, source, hits } of offenders) {
    console.error(`  ${relative(process.cwd(), file)} — ${hits.length} hit(s)`);
    for (const at of hits.slice(0, MAX_HITS_PER_FILE)) console.error(`    ${excerpt(source, at)}`);
    if (hits.length > MAX_HITS_PER_FILE) console.error(`    … and ${hits.length - MAX_HITS_PER_FILE} more`);
    console.error("");
  }
  console.error(
    "Safari before 16.4 (every iOS 15 device, iOS 16.0–16.3) cannot parse `(?<=` / `(?<!`: the whole " +
      "chunk fails to parse, every module in it is gone for those visitors, and error tracking files it as a " +
      "stackless \"invalid group specifier name\" against the analytics provider. Find the dependency that " +
      "put it there (the excerpt usually names it; `grep -rl` the pattern under node_modules), then pin " +
      "or override it to a version without it in front/package.json — or, if it is our own code, rewrite " +
      "the pattern with a consuming group.",
  );
  return 1;
}

process.exit(main());
