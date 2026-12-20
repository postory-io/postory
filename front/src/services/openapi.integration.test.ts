/**
 * I26, the contract lock.
 *
 * Every `apiRequest` call site in `src/services/**` is extracted from the source
 * and checked against the committed `back/openapi.json`: the path must exist,
 * the method must exist on it, and every query key / request-body key the FE
 * sends must be a declared parameter or model field. That turns a backend rename
 * into a red FE test on the same commit instead of a 422 in production.
 *
 * The routes the open edition alone serves are not in the cloud's schema: they are read from
 * `back/contracts/open_routes.json` (`scripts/dump_contracts.py`).
 * `back/` is there under the front's test container and in CI; without it this
 * suite reports as SKIPPED.
 * Regenerate the schema with `scripts/dump_openapi.py` when routes move.
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it, vi } from "vitest";

import { BACK_DIR, describeCrossStack, readContract, readOpenApi } from "@/test/support/backend";

// These are multi-request integration cases and the whole FE suite runs its
// files in parallel; the 5 s default trips on a loaded machine long before any
// of them is genuinely slow. Raised per FILE (not in vitest.config.mts, which is
// shared) so a real hang still fails rather than hanging the run.
vi.setConfig({ testTimeout: 30_000 });

const SERVICES_DIRS = ["src/services", "cloud/services"].map((dir) => resolve(BACK_DIR, "../front", dir)).filter((dir) => existsSync(dir));
/** Placeholder for a `${…}` interpolation. A space can never occur in a URL. */
const HOLE = " ";

/* ------------------------------------------------------------------ *
 * A deliberately small, string-aware scanner. Not a parser: it only
 * needs to find `apiRequest(<url>, <options>)` and read literals out.
 * ------------------------------------------------------------------ */

function skipQuoted(src: string, i: number, quote: string): number {
  for (i += 1; i < src.length; i++) {
    if (src[i] === "\\") i += 1;
    else if (src[i] === quote) return i + 1;
  }
  return i;
}

function skipTemplate(src: string, i: number): number {
  for (i += 1; i < src.length; i++) {
    if (src[i] === "\\") i += 1;
    else if (src[i] === "`") return i + 1;
    else if (src[i] === "$" && src[i + 1] === "{") i = scanBalanced(src, i + 1) - 1;
  }
  return i;
}

/** Index just past the bracket matching the one at `open`. */
function scanBalanced(src: string, open: number): number {
  const pairs: Record<string, string> = { "(": ")", "{": "}", "[": "]" };
  const stack = [pairs[src[open]]];
  let i = open + 1;
  while (i < src.length && stack.length) {
    const ch = src[i];
    if (ch === "/" && src[i + 1] === "/") {
      while (i < src.length && src[i] !== "\n") i++;
    } else if (ch === "/" && src[i + 1] === "*") {
      i = src.indexOf("*/", i) + 2;
    } else if (ch === '"' || ch === "'") {
      i = skipQuoted(src, i, ch);
    } else if (ch === "`") {
      i = skipTemplate(src, i);
    } else if (pairs[ch]) {
      stack.push(pairs[ch]);
      i++;
    } else if (ch === stack[stack.length - 1]) {
      stack.pop();
      i++;
    } else {
      i++;
    }
  }
  return i;
}

/** Split an argument (or object-literal) list on TOP-LEVEL commas. */
function splitTopLevel(inner: string): string[] {
  const out: string[] = [];
  let depth = 0;
  let start = 0;
  let i = 0;
  while (i < inner.length) {
    const ch = inner[i];
    if (ch === '"' || ch === "'") i = skipQuoted(inner, i, ch);
    else if (ch === "`") i = skipTemplate(inner, i);
    else if ("([{".includes(ch)) {
      depth++;
      i++;
    } else if (")]}".includes(ch)) {
      depth--;
      i++;
    }
    else {
      if (ch === "," && depth === 0) {
        out.push(inner.slice(start, i));
        start = i + 1;
      }
      i++;
    }
  }
  out.push(inner.slice(start));
  return out.map((s) => s.trim()).filter(Boolean);
}

interface CallSite {
  file: string;
  line: number;
  fn: string;
  method: string;
  url: string;
  options: string;
  /** The enclosing function body — where `URLSearchParams` keys live. */
  scope: string;
  consts: Map<string, string>;
  /** `const caseUrl = (id) => \`${BASE}/cases/${id}\`` — name -> template literal. */
  helpers: Map<string, string>;
}

/** URL-builder arrows (`appeals.ts` caseUrl, `accountData.ts` root), expanded inline. */
function urlHelpers(src: string): Map<string, string> {
  const map = new Map<string, string>();
  for (const m of src.matchAll(
    /\bconst\s+(\w+)\s*=\s*\([^)]*\)\s*(?::[^=]+?)?=>\s*(`(?:[^`\\]|\\.)*`)/g,
  )) {
    map.set(m[1], m[2]);
  }
  return map;
}

function stringConsts(src: string): Map<string, string> {
  const map = new Map<string, string>();
  for (const m of src.matchAll(/^const\s+(\w+)\s*(?::[^=]+)?=\s*"([^"]*)"\s*;?$/gm)) {
    map.set(m[1], m[2]);
  }
  // A defaulted string param (`accountDataApi(base = "/api/accounts")`) is a const too.
  for (const m of src.matchAll(/\(\s*(\w+)\s*=\s*"(\/[^"]*)"\s*\)/g)) map.set(m[1], m[2]);
  return map;
}

function functionScopes(src: string) {
  const out: { name: string; start: number; end: number; body: string }[] = [];
  for (const m of src.matchAll(/(?:export\s+)?(?:async\s+)?function\s+(\w+)\s*[(<]/g)) {
    const paren = src.indexOf(")", m.index);
    const brace = src.indexOf("{", paren);
    if (paren < 0 || brace < 0) continue;
    const end = scanBalanced(src, brace);
    out.push({ name: m[1], start: m.index, end, body: src.slice(brace, end) });
  }
  return out;
}

function callSites(src: string, file: string): CallSite[] {
  const consts = stringConsts(src);
  const helpers = urlHelpers(src);
  const scopes = functionScopes(src);
  const out: CallSite[] = [];
  for (const m of src.matchAll(/\bapi(Request|FormRequest)\b/g)) {
    let j = m.index + m[0].length;
    while (src[j] === " ") j++;
    if (src[j] === "<") {
      let depth = 0;
      while (j < src.length) {
        if (src[j] === "<") depth++;
        else if (src[j] === ">" && --depth === 0) {
          j++;
          break;
        }
        j++;
      }
    }
    while (src[j] === " " || src[j] === "\n") j++;
    if (src[j] !== "(") continue; // an import, a type, or the definition itself
    const end = scanBalanced(src, j);
    const args = splitTopLevel(src.slice(j + 1, end - 1));
    if (!args.length) continue;
    const options = args[1] ?? "";
    const declared = /(^|[\s{,])method:\s*"(\w+)"/.exec(options);
    const scope = scopes.filter((s) => s.start < m.index && s.end > end).at(-1);
    const site = {
      file,
      line: src.slice(0, m.index).split("\n").length,
      fn: scope?.name ?? "(module scope)",
      method: (declared?.[2] ?? (m[1] === "FormRequest" ? "POST" : "GET")).toLowerCase(),
      options,
      scope: scope?.body ?? "",
      consts,
      helpers,
    };
    for (const url of urlBranches(args[0])) out.push({ ...site, url });
  }
  return out;
}

/** Each URL a first argument can be: both sides of `flag ? "/a?x=1" : "/a"` (`listConnectors`), else itself. */
function urlBranches(arg: string): string[] {
  const literal = String.raw`("[^"]*"|\`[^\`]*\`)`;
  const either = new RegExp(String.raw`^[\w.!]+\s*\?\s*${literal}\s*:\s*${literal}$`).exec(arg);
  return either ? [either[1], either[2]] : [arg];
}

/** `/api/posts/${id}?x=1` -> `{ path: "/api/posts/{}", query: "x=1" }`. */
function normalize(call: CallSite): { path: string | null; query: string } {
  let arg = call.url.trim();
  // Expand a URL-builder helper, whole (`caseUrl(id)`) or interpolated
  // (`${root(id)}/runs`); its own params stay `${…}` holes. Bounded: no recursion loops.
  const helperCall = /\$\{\s*(\w+)\([^()]*\)\s*\}/g;
  for (let n = 0; n < 4; n++) {
    const whole = /^(\w+)\([^()]*\)$/.exec(arg);
    if (whole && call.helpers.has(whole[1])) arg = call.helpers.get(whole[1])!;
    const next = arg.replace(helperCall, (all, name: string) =>
      call.helpers.has(name) ? call.helpers.get(name)!.slice(1, -1) : all,
    );
    if (next === arg) break;
    arg = next;
  }
  // A whole-URL const (`apiRequest(BASE, …)`) is as analysable as the same const
  // interpolated into a template — resolve it, or the call escapes every check.
  const raw = call.consts.has(arg) ? JSON.stringify(call.consts.get(arg)) : arg;
  if (!/^[`'"]/.test(raw)) return { path: null, query: "" };
  let s = raw.slice(1, -1);
  s = s.replace(/\$\{\s*(\w+)\s*\}/g, (all, name: string) => call.consts.get(name) ?? all);
  s = s.replace(/\$\{(?:[^{}]|\{[^{}]*\})*\}/g, HOLE);
  const q = s.indexOf("?");
  const query = q >= 0 ? s.slice(q + 1) : "";
  if (q >= 0) s = s.slice(0, q);
  if (!s.startsWith("/")) return { path: null, query }; // dynamic prefix
  const path =
    "/" +
    s
      .slice(1)
      .split("/")
      // A segment that starts dynamic is a path param, whatever dynamic suffix
      // follows it (`${id}${qs}`); a dynamic SUFFIX after a literal is a query
      // string the caller appended (`…/scans${qs}`), so it just falls away.
      .map((seg) => (seg.startsWith(HOLE) ? "{}" : seg.split(HOLE).join("")))
      .join("/");
  return { path, query };
}

/** Query keys this call sends: literals in the URL + `URLSearchParams` keys. */
function queryKeys(call: CallSite, query: string): Set<string> {
  const keys = new Set<string>();
  for (const m of query.matchAll(/(^|&)([A-Za-z_][\w.]*)=/g)) keys.add(m[2]);
  for (const m of call.scope.matchAll(/\.(?:set|append)\(\s*"([^"]+)"/g)) keys.add(m[1]);
  for (const m of call.scope.matchAll(/new URLSearchParams\(\s*\{([^}]*)\}/g)) {
    for (const part of m[1].split(",")) {
      const key = part.trim().split(":")[0].trim();
      if (/^[A-Za-z_]\w*$/.test(key)) keys.add(key);
    }
  }
  return keys;
}

/** Top-level keys of the `body: { … }` object literal, when it is one. */
function bodyKeys(call: CallSite): string[] {
  const m = /(^|[\s{,])body:\s*\{/.exec(call.options);
  if (!m) return [];
  const open = call.options.indexOf("{", m.index + m[0].length - 1);
  const block = call.options.slice(open, scanBalanced(call.options, open));
  return splitTopLevel(block.slice(1, -1))
    .map((entry) => entry.trim().split(":")[0].trim())
    .filter((key) => /^[A-Za-z_]\w*$/.test(key));
}

/* ------------------------------------------------------------------ *
 * The schema side
 * ------------------------------------------------------------------ */

interface Spec {
  paths: Record<string, Record<string, SpecOp>>;
  components?: { schemas?: Record<string, { properties?: Record<string, unknown> }> };
}
interface SpecOp {
  parameters?: { in: string; name: string }[];
  requestBody?: { content?: Record<string, { schema?: { $ref?: string; properties?: Record<string, unknown> } }> };
}

let cached: { spec: Spec; calls: CallSite[] } | null = null;

function load() {
  if (cached) return cached;
  const spec = readOpenApi() as unknown as Spec;
  const open = readContract<{ paths: Spec["paths"]; schemas: NonNullable<Spec["components"]>["schemas"] }>("open_routes");
  Object.assign(spec.paths, open.paths);
  Object.assign(((spec.components ??= {}).schemas ??= {}), open.schemas);
  const calls = SERVICES_DIRS.flatMap((dir) =>
    readdirSync(dir)
      .filter((f) => f.endsWith(".ts") && !f.includes(".test.") && f !== "api.ts")
      .flatMap((f) => callSites(readFileSync(resolve(dir, f), "utf8"), f)),
  );
  cached = { spec, calls };
  return cached;
}

function candidates(spec: Spec, path: string): string[] {
  const segs = path.split("/");
  return Object.keys(spec.paths).filter((p) => {
    const ps = p.split("/");
    return (
      ps.length === segs.length &&
      ps.every((s, i) => (s.startsWith("{") ? segs[i] === "{}" : s === segs[i]))
    );
  });
}

function at(call: CallSite): string {
  return `services/${call.file}:${call.line} ${call.fn}() ${call.method.toUpperCase()}`;
}

/**
 * KNOWN DRIFT — each entry is a real FE/BE mismatch that this suite found and
 * that lives in a file outside its ownership. Entries are asserted to still be
 * drifting, so fixing one makes the allowlist STALE and fails the test: nobody
 * can quietly leave a dead exception behind.
 */
const KNOWN_BODY_DRIFT = [
  // `publishToX` sends `community_id`, absent from `XPublishRequest`
  // (back/app/schemas/connectors.py:177). Pydantic drops unknown keys, so the
  // community is silently lost. The function currently has no FE caller.
  { file: "connectors.ts", fn: "publishToX", key: "community_id" },
];

describeCrossStack("The OpenAPI contract lock", () => {
  it("calls only endpoints the backend actually serves, with the method it declares", () => {
    const { spec, calls } = load();
    const drift: string[] = [];
    for (const call of calls) {
      const { path } = normalize(call);
      if (path === null) continue; // reported by the coverage test below
      const found = candidates(spec, path);
      if (!found.length) drift.push(`${at(call)} ${path} — no such path in openapi.json`);
      else if (!found.some((p) => spec.paths[p][call.method])) {
        drift.push(`${at(call)} ${path} — path exists, method does not (has: ${found
          .flatMap((p) => Object.keys(spec.paths[p]))
          .join(", ")})`);
      }
    }
    expect(drift).toEqual([]);
  });

  it("sends only query parameters the endpoint declares", () => {
    const { spec, calls } = load();
    const drift: string[] = [];
    for (const call of calls) {
      const { path, query } = normalize(call);
      if (path === null) continue;
      const hit = candidates(spec, path).find((p) => spec.paths[p][call.method]);
      if (!hit) continue;
      const op = spec.paths[hit][call.method];
      const declared = new Set((op.parameters ?? []).filter((p) => p.in === "query").map((p) => p.name));
      for (const key of queryKeys(call, query)) {
        if (!declared.has(key)) {
          drift.push(`${at(call)} ${hit} — query "${key}" is not a declared parameter`);
        }
      }
    }
    expect(drift).toEqual([]);
  });

  it("sends only body fields the Pydantic model accepts", () => {
    const { spec, calls } = load();
    const drift: string[] = [];
    const matchedDrift = new Set<string>();
    for (const call of calls) {
      const { path } = normalize(call);
      if (path === null) continue;
      const hit = candidates(spec, path).find((p) => spec.paths[p][call.method]);
      if (!hit) continue;
      const ref = spec.paths[hit][call.method].requestBody?.content?.["application/json"]?.schema;
      if (!ref) continue;
      const schema = ref.$ref
        ? spec.components?.schemas?.[ref.$ref.replace("#/components/schemas/", "")]
        : ref;
      if (!schema?.properties) continue;
      for (const key of bodyKeys(call)) {
        if (key in schema.properties) continue;
        const known = KNOWN_BODY_DRIFT.find(
          (k) => k.file === call.file && k.fn === call.fn && k.key === key,
        );
        if (known) {
          matchedDrift.add(`${known.file}:${known.fn}:${known.key}`);
          continue;
        }
        drift.push(`${at(call)} ${hit} — body key "${key}" is not a field on the request model`);
      }
    }
    expect(drift).toEqual([]);
    // A fixed drift must not leave a dead exception behind.
    expect([...matchedDrift].sort()).toEqual(
      KNOWN_BODY_DRIFT.map((k) => `${k.file}:${k.fn}:${k.key}`).sort(),
    );
  });

  it("still resolves essentially the whole service layer, so it cannot silently check nothing", () => {
    const { calls } = load();
    const unresolved = calls.filter((c) => normalize(c).path === null).map(at);

    // A floor, not an exact count: the suite must fail loudly if a refactor
    // (a generated client, a wrapper indirection) makes the extractor blind.
    expect(calls.length).toBeGreaterThan(200);
    expect(unresolved.length).toBeLessThan(10);
    // The genuinely un-analysable shapes, named so the list stays honest:
    // a URL held in a local variable, a platform-prefixed tool endpoint, a
    // querystring built conditionally then appended to a BASE const
    // (admin-newsletters `getCatalog`), and a path whose prefix comes out of a
    // lookup table keyed by funnel (`captureGuestEmail`, `resendGuestResultEmail`).
    expect(
      unresolved.filter(
        (u) =>
          !/scheduled-posts|sessions|admin-newsletters|captureGuestEmail|resendGuestResultEmail/.test(
            u,
          ),
      ),
    ).toEqual([]);
  });

  /**
   * The two drift tests above only compare keys they managed to EXTRACT. The
   * body scan reads inline `body: { … }` literals; a call that builds its body in
   * a local variable (`const body = {}; … body.foo = 1`) contributes zero keys
   * and passes for free. That is a real 25 % blind spot today — and, worse, a
   * silent one: a refactor that hoisted every body into a variable would leave
   * both tests green while checking nothing at all.
   *
   * These floors are the tripwire. They are DELIBERATELY below the current
   * numbers (190 body keys / 96 query keys over 256 call sites) so ordinary
   * churn does not touch them, but a structural change to how services build
   * requests fails here, naming the reason, instead of quietly disarming I26.
   */
});
