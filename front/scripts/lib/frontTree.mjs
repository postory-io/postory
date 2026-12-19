/**
 * The two source trees of the front, for the scripts that read it as files. `@/x` is `cloud/x` when the
 * cloud edition has it and `src/x` otherwise (tsconfig.json says the same), and a closed page sits in a
 * `(cloud)` route group, which is no part of its address.
 */
import { existsSync, statSync } from "node:fs";
import { join } from "node:path";

export const TREES = ["cloud", "src"];
export const CLOUD_GROUP = "(cloud)";

/** The file `@/rest` names: `find` answers a path without its extension with the file, or null. */
export function aliased(frontDir, rest, find) {
  for (const tree of TREES) {
    const file = find(join(frontDir, tree, rest));
    if (file) return file;
  }
  return null;
}

/** The directories one segment may be found in below `dir`: itself, and its `(cloud)` group's. */
const among = (dir, segment) => [join(dir, segment), join(dir, CLOUD_GROUP, segment)];

/** Every directory that can hold files of the route `segments` below `root`, the group's forms included. */
export function routeDirs(root, segments) {
  let dirs = [root];
  for (const segment of segments) {
    dirs = dirs.flatMap((dir) => among(dir, segment)).filter((dir) => existsSync(dir) && statSync(dir).isDirectory());
  }
  return dirs.flatMap((dir) => [dir, join(dir, CLOUD_GROUP)]).filter((dir) => existsSync(dir));
}

/** A path with neither the tree nor the route group in it: `src/…` whichever edition holds the file. */
export const plainPath = (rel) => rel.replace(/^cloud\//, "src/").replaceAll(`/${CLOUD_GROUP}/`, "/");

/** Every file or folder that is `src/<rel>` (no tree, no route group in `rel`), the cloud edition's first. */
export function places(frontDir, rel) {
  return TREES.flatMap((tree) => {
    let found = [join(frontDir, tree)];
    for (const segment of rel.split("/").filter(Boolean)) found = found.flatMap((dir) => among(dir, segment)).filter((path) => existsSync(path));
    return found;
  });
}
