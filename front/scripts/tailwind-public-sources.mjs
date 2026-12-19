// @ts-check
/**
 * Which files Tailwind scans for the ROOT stylesheet, `src/app/globals.css`
 * (phone CWV). A PostCSS plugin, run before Tailwind's.
 *
 * Every page blocks its first paint on the root stylesheet. Scanning the whole
 * front for it (Tailwind's default) put every utility the admin, the app and
 * the Studio use into the CSS a visitor's first checker visit waited on — 259
 * KB raw, 221 KB of it utilities. So the utilities split in two:
 *
 *   - globals.css (every page): the utilities of the files a CORE route
 *     imports, directly or through any chain of imports — computed here, at
 *     build time, from the import graph, so a component a public page starts
 *     to render is covered by the next build with nothing to keep in step;
 *   - `app-utilities.css` (FULL_SHEET): every utility in the front, as before.
 *     A route opts out of the core by importing it from its layout (the app,
 *     admin, settings, the guest tools' report trees): its files then stay out
 *     of globals.css, and it loads both sheets. Any other module that imports
 *     it ends the walk the same way: what it imports loads with that sheet —
 *     the root providers' dialogs, which a public page loads on first open
 *     (components/providers/rootDialogs.tsx).
 *
 * The full sheet is a SUPERSET of globals.css and always loads after it (a
 * nested layout's CSS follows the root's), so the cascade order Tailwind
 * sorted holds on every page and after any client navigation — React keeps a
 * stylesheet once inserted, and two partial utility sheets loaded in either
 * order would let `p-4` beat `px-2` or `hidden` beat `md:flex`.
 *
 * Production builds only. `next dev` scans the whole front for globals.css as
 * before: a dev server keeps its PostCSS result while files change, so a list
 * computed at its start would miss a component added during the session.
 */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";

import { aliased } from "./lib/frontTree.mjs";

/** The stylesheet holding every utility; a layout importing it opts its routes out of the core. */
export const FULL_SHEET = "app-utilities.css";

/** Next's special files that render a route segment. */
const ENTRY_RE =
  /^(?:page|layout|template|loading|error|not-found|global-error|default|forbidden|unauthorized)\.(?:tsx|ts|jsx|js)$/;
const CODE_EXTS = [".tsx", ".ts", ".jsx", ".js", ".mjs", ".cjs"];
const RESOLVE_EXTS = [...CODE_EXTS, ".json"];
/** `from "x"`, `import("x")`, `require("x")` and the side-effect `import "x"`. */
const SPECIFIER_RE = /(?:\bfrom\s*|\bimport\s*\(\s*|\brequire\s*\(\s*|\bimport\s+)["']([^"']+)["']/g;
const USES_FULL_SHEET_RE = new RegExp(`["'][^"']*/${FULL_SHEET.replace(".", "\\.")}["']`);
const isTest = (/** @type {string} */ file) =>
  /\.(?:test|spec)\.[cm]?[jt]sx?$/.test(file) || file.includes(`${sep}__tests__${sep}`);

/** @param {string} dir @returns {string[]} */
function walk(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    return entry.isDirectory() ? walk(path) : [path];
  });
}

/** @param {string} base @returns {string | null} */
function resolveFile(base) {
  if (existsSync(base) && statSync(base).isFile()) return base;
  for (const ext of RESOLVE_EXTS) if (existsSync(base + ext)) return base + ext;
  for (const ext of CODE_EXTS) {
    const index = join(base, "index" + ext);
    if (existsSync(index)) return index;
  }
  return null;
}

/**
 * A first-party specifier as an absolute path, or null (a package, a missing file).
 * @param {string} spec @param {string} fromFile @param {string} frontDir
 */
function resolveSpecifier(spec, fromFile, frontDir) {
  const bare = spec.split("?")[0];
  let file;
  if (bare.startsWith("@/")) file = aliased(frontDir, bare.slice(2), resolveFile);
  else if (bare.startsWith(".")) file = resolveFile(resolve(dirname(fromFile), bare));
  else return null;
  return file && file.startsWith(frontDir + sep) ? file : null;
}

/**
 * True when the entry, or a layout above it (below `src/app`), imports the full sheet.
 * @param {string} entry @param {string} appDir
 */
function usesFullSheet(entry, appDir) {
  if (USES_FULL_SHEET_RE.test(readFileSync(entry, "utf8"))) return true;
  for (let dir = dirname(entry); dir !== appDir && dir.startsWith(appDir); dir = dirname(dir)) {
    const layout = resolveFile(join(dir, "layout"));
    if (layout && USES_FULL_SHEET_RE.test(readFileSync(layout, "utf8"))) return true;
  }
  return false;
}

/**
 * The route entries under `src/app` and whether each loads the full sheet.
 * @param {string} frontDir
 * @returns {{ file: string, full: boolean }[]}
 */
export function routeEntries(frontDir) {
  const appDir = join(frontDir, "src", "app");
  return walk(appDir)
    .filter((file) => ENTRY_RE.test(file.slice(file.lastIndexOf(sep) + 1)) && !isTest(file))
    .map((file) => ({ file, full: usesFullSheet(file, appDir) }))
    .sort((a, b) => a.file.localeCompare(b.file));
}

/**
 * Every first-party file a core route (one that does not load the full sheet)
 * imports, transitively — static and dynamic imports alike — minus tests and
 * stylesheets. A module that imports the full sheet ends its branch: it and
 * what it imports load with that sheet, so they are not in the list.
 * Absolute paths, sorted.
 * @param {string} frontDir
 * @returns {string[]}
 */
export function publicSourceFiles(frontDir) {
  const queue = routeEntries(frontDir)
    .filter((entry) => !entry.full)
    .map((entry) => entry.file);
  const seen = new Set();
  const loadsFullSheet = new Set();
  while (queue.length > 0) {
    const file = /** @type {string} */ (queue.pop());
    if (seen.has(file) || isTest(file)) continue;
    seen.add(file);
    if (!CODE_EXTS.some((ext) => file.endsWith(ext))) continue;
    const code = readFileSync(file, "utf8");
    if (USES_FULL_SHEET_RE.test(code)) {
      loadsFullSheet.add(file);
      continue;
    }
    for (const match of code.matchAll(SPECIFIER_RE)) {
      const target = resolveSpecifier(match[1], file, frontDir);
      if (target && !seen.has(target)) queue.push(target);
    }
  }
  return [...seen].filter((file) => !file.endsWith(".css") && !loadsFullSheet.has(file)).sort();
}

/**
 * The PostCSS plugin. On `src/app/globals.css` only, it appends one `@source`
 * per core file in a production build, or the whole front in any other.
 * globals.css imports Tailwind with `source(none)`, so without this plugin it
 * would carry no utilities at all — a loud failure, never a silent one.
 * @param {{ production?: boolean }} [options]
 */
export default function tailwindPublicSources(options = {}) {
  const production = options.production ?? process.env.NODE_ENV === "production";
  return {
    postcssPlugin: "tailwind-public-sources",
    /** @param {import("postcss").Root} root @param {import("postcss").Helpers} helpers */
    Once(root, { result, AtRule }) {
      const from = result.opts.from ? resolve(result.opts.from) : "";
      if (!from.endsWith(`${sep}src${sep}app${sep}globals.css`)) return;
      const cssDir = dirname(from);
      const frontDir = resolve(cssDir, "..", "..");
      const sources = production ? publicSourceFiles(frontDir) : [frontDir];
      for (const file of sources) {
        root.append(new AtRule({ name: "source", params: JSON.stringify(relative(cssDir, file) || ".") }));
      }
    },
  };
}
tailwindPublicSources.postcss = true;
