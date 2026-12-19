/**
 * Scoped environment variables.
 *
 * `vi.stubEnv` already restores on `vi.unstubAllEnvs()`, but vitest.config's
 * `restoreMocks` does NOT unstub envs — so a leaked `NODE_ENV=production`
 * silently changes every later test in the file. `withEnv` makes the scope
 * explicit and restores even when the body throws.
 */
import { vi } from "vitest";

export type EnvPatch = Record<string, string | undefined>;

export function withEnv<T>(patch: EnvPatch, fn: () => T): T;
export function withEnv<T>(patch: EnvPatch, fn: () => Promise<T>): Promise<T>;
export function withEnv<T>(patch: EnvPatch, fn: () => T | Promise<T>): T | Promise<T> {
  const previous: EnvPatch = {};
  for (const [key, value] of Object.entries(patch)) {
    previous[key] = process.env[key];
    if (value === undefined) delete process.env[key];
    else vi.stubEnv(key, value);
  }
  const restore = () => {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  };
  let result: T | Promise<T>;
  try {
    result = fn();
  } catch (err) {
    restore();
    throw err;
  }
  if (result instanceof Promise) return result.finally(restore);
  restore();
  return result;
}

/**
 * Set env vars for the rest of the current test and register no cleanup — for
 * the `beforeEach`/`afterEach` style. Pair with `vi.unstubAllEnvs()`.
 */
export function stubEnv(patch: EnvPatch): void {
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined) delete process.env[key];
    else vi.stubEnv(key, value);
  }
}
