/**
 * The front's source as files, for tests that read it. A closed page or module lives in
 * `cloud/` or a `(cloud)` route group; a test names every one by its plain `src` path.
 */
import { readdirSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { places, plainPath, TREES } from "../../../scripts/lib/frontTree.mjs";

export const FRONT = resolve(fileURLToPath(import.meta.url), "../../../..");

/** Every file or folder at `src/<rel>`: the two editions', when both have one. */
export const srcPlaces = (rel: string): string[] => places(FRONT, rel);

/** The one the running edition uses. Where there is none: the plain path, for a reader's clear ENOENT. */
export const srcPath = (rel: string): string => srcPlaces(rel)[0] ?? join(FRONT, "src", rel);

/** `app/[lang]/pricing/page.tsx`, whichever tree or group holds the file. */
export const plainRel = (full: string): string => plainPath(relative(FRONT, full)).replace(/^src\//, "");

/** Both trees' roots. */
export const ROOTS: string[] = TREES.map((tree) => join(FRONT, tree));

/** Every file below the folders, or the file itself. */
export function filesUnder(path: string): string[] {
  if (!statSync(path).isDirectory()) return [path];
  return readdirSync(path).flatMap((name) => filesUnder(join(path, name)));
}
