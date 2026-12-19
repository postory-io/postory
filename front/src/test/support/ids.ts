/**
 * Id generation for factories.
 *
 * Unique per call (never a module counter shared across files — vitest runs
 * files in parallel workers and a counter would collide), but short enough to
 * read in a failure diff.
 */

/** 8 hex chars, e.g. "". */
export function uid(): string {
  return crypto.randomUUID().slice(0, 8);
}

/** A full uuid4 — use where the code under test parses/validates the shape. */
export function uuid(): string {
  return crypto.randomUUID();
}

/** `${prefix}-${uid()}`, e.g. `postId("post")` -> "post-3f9a1c02". */
export function prefixedId(prefix: string): string {
  return `${prefix}-${uid()}`;
}
