/**
 * Read the BACKEND source from a frontend test.
 *
 * The FE/BE parity tests (char limits, media-preflight strings, LimitExceeded
 * codes) must never assert against a hardcoded copy of a backend value — the
 * copy is exactly the thing that rots. These helpers read the real file, so a
 * backend change fails the FE test on the same commit.
 *
 * When a backend file moves, exactly ONE helper throws with the path it looked
 * for, instead of seven tests failing with cryptic diffs.
 */
import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe } from "vitest";

const HERE = dirname(fileURLToPath(import.meta.url));

/** Walk up from this file until a directory holding both `back/` and `front/` appears. */
function findRepoRoot(): string {
  let dir = HERE;
  for (let i = 0; i < 8; i++) {
    if (existsSync(resolve(dir, "back")) && existsSync(resolve(dir, "front"))) return dir;
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  // front/src/test/support -> repo root, when the walk found nothing.
  return resolve(HERE, "../../../..");
}

export const REPO_ROOT = findRepoRoot();
export const BACK_DIR = resolve(REPO_ROOT, "back");
export const CONTRACTS_DIR = resolve(BACK_DIR, "contracts");

/**
 * Is the backend source tree reachable from this process?
 *
 * It is in every normal run: the front's test container mounts the whole checkout,
 * and CI checks it out. A run with `front/` alone lacks it: use `describeCrossStack`
 * so that run reports these suites as skipped instead of red.
 */
export const BACKEND_AVAILABLE = existsSync(BACK_DIR);

/**
 * `describe` for FE/BE parity suites. Skips (loudly, by name) when `back/` is
 * not mounted, so an in-container run is honest about what it did not check.
 */
export const describeCrossStack: typeof describe | typeof describe.skip = BACKEND_AVAILABLE
  ? describe
  : describe.skip;

/** Read a file under `back/`, the running edition's: the hosted edition's own first. Throws naming the path if it moved. */
export function readBackendSource(relPath: string): string {
  const closed = resolve(BACK_DIR, "cloud", relPath);
  const full = existsSync(closed) ? closed : resolve(BACK_DIR, relPath);
  if (!existsSync(full)) {
    throw new Error(
      `readBackendSource: back/${relPath} does not exist (looked at ${full}). ` +
        "The backend module moved — update the ONE test helper call, not the assertions.",
    );
  }
  return readFileSync(full, "utf8");
}

/**
 * Read a machine-readable contract from `back/contracts/*.json`.
 * Prefer this over parsing Python whenever a contract file exists — parity
 * tables (media preflight strings, char limits, limit codes) must read from the
 * contract, never from a copy pasted into the test.
 */
export function readContract<T = unknown>(name: string): T {
  const file = name.endsWith(".json") ? name : `${name}.json`;
  const full = resolve(CONTRACTS_DIR, file);
  if (!existsSync(full)) {
    throw new Error(
      `readContract: back/contracts/${file} does not exist. ` +
        "Either the contract was never generated, or it moved.",
    );
  }
  return JSON.parse(readFileSync(full, "utf8")) as T;
}

/** True when `back/contracts/<name>.json` exists — lets a test skip cleanly. */
export function hasContract(name: string): boolean {
  const file = name.endsWith(".json") ? name : `${name}.json`;
  return existsSync(resolve(CONTRACTS_DIR, file));
}

/**
 * Read a contract, or fall back to `fallback` when the backend tree is not
 * mounted. For fixtures that merely WANT the real list; a parity ASSERTION must
 * use `readContract` under `describeCrossStack` so it can never silently pass.
 */
export function readContractOr<T>(name: string, fallback: T): T {
  return hasContract(name) ? readContract<T>(name) : fallback;
}

/** The committed OpenAPI snapshot (`back/openapi.json`). */
export function readOpenApi(): Record<string, unknown> {
  const full = resolve(BACK_DIR, "openapi.json");
  if (!existsSync(full)) {
    throw new Error("readOpenApi: back/openapi.json is missing — run scripts/dump_openapi.py");
  }
  return JSON.parse(readFileSync(full, "utf8"));
}

/* ------------------------------------------------------------------ *
 * Tiny Python-source extractors. Deliberately dumb and strict: they
 * throw when the shape they expect is not found, so a refactor on the
 * backend produces one clear failure instead of a silent empty set.
 * ------------------------------------------------------------------ */

/** A string set/list/tuple literal, optionally wrapped in `frozenset(...)` -> Set. */
export function pyStringSet(src: string, name: string): Set<string> {
  const match = new RegExp(
    `^\\s*${name}\\s*(?::[^=]+)?=\\s*(?:frozenset\\s*\\(\\s*)?([\\[({])`,
    "m",
  ).exec(src);
  if (!match) throw new Error(`pyStringSet: no assignment to ${name} found`);
  const open = match[1];
  const close = open === "[" ? "]" : open === "(" ? ")" : "}";
  const start = match.index + match[0].length - 1;
  const body = sliceBalanced(src, start, open, close);
  const values = [...body.matchAll(/(['"])((?:\\.|(?!\1).)*)\1/g)].map((m) => m[2]);
  if (values.length === 0) throw new Error(`pyStringSet: ${name} has no string literals`);
  return new Set(values);
}

/** `NAME = 280` / `NAME: int = 280` -> 280. */
export function pyIntConst(src: string, name: string): number {
  const match = new RegExp(`^\\s*${name}\\s*(?::[^=]+)?=\\s*(-?\\d[\\d_]*)`, "m").exec(src);
  if (!match) throw new Error(`pyIntConst: no int assignment to ${name} found`);
  return Number(match[1].replace(/_/g, ""));
}

/** `Name = Literal["a", "b"]` -> Set{"a","b"}. */
export function pyLiteralUnion(src: string, name: string): Set<string> {
  const match = new RegExp(`^\\s*${name}\\s*(?::[^=]+)?=\\s*Literal\\[`, "m").exec(src);
  if (!match) throw new Error(`pyLiteralUnion: no Literal assignment to ${name} found`);
  const start = match.index + match[0].length - 1;
  const body = sliceBalanced(src, start, "[", "]");
  return new Set([...body.matchAll(/(['"])((?:\\.|(?!\1).)*)\1/g)].map((m) => m[2]));
}

/** `NAME = {"a": 1, "b": 2}` -> Map of string -> number. */
export function pyIntMap(src: string, name: string): Map<string, number> {
  const match = new RegExp(`^\\s*${name}\\s*(?::[^=]+)?=\\s*\\{`, "m").exec(src);
  if (!match) throw new Error(`pyIntMap: no dict assignment to ${name} found`);
  const body = sliceBalanced(src, match.index + match[0].length - 1, "{", "}");
  const out = new Map<string, number>();
  for (const m of body.matchAll(/(['"])((?:\\.|(?!\1).)*)\1\s*:\s*(-?\d[\d_]*)/g)) {
    out.set(m[2], Number(m[3].replace(/_/g, "")));
  }
  if (out.size === 0) throw new Error(`pyIntMap: ${name} produced no entries`);
  return out;
}

/** `export type Name = "a" | "b"` in a TS source -> Set{"a","b"}. */
export function tsUnion(src: string, name: string): Set<string> {
  const match = new RegExp(`export\\s+type\\s+${name}\\s*=([\\s\\S]*?);`, "m").exec(src);
  if (!match) throw new Error(`tsUnion: no "export type ${name}" found`);
  const values = [...match[1].matchAll(/(['"])((?:\\.|(?!\1).)*)\1/g)].map((m) => m[2]);
  if (values.length === 0) throw new Error(`tsUnion: ${name} has no string members`);
  return new Set(values);
}

/** Return the text between a bracket at `openIndex` and its match. */
function sliceBalanced(src: string, openIndex: number, open: string, close: string): string {
  let depth = 0;
  for (let i = openIndex; i < src.length; i++) {
    const ch = src[i];
    if (ch === open) depth++;
    else if (ch === close) {
      depth--;
      if (depth === 0) return src.slice(openIndex + 1, i);
    }
  }
  throw new Error(`sliceBalanced: unbalanced "${open}" starting at ${openIndex}`);
}
