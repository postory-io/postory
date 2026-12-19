/**
 * The theme's colours, read out of front/src/app/globals.css — the one place a
 * palette colour is set. Code that cannot read a CSS variable (the back's
 * letters, MCP cards and share cards; a <meta name="theme-color">) takes the
 * generated palette.json instead, never a hand copy:
 * `node scripts/gen-theme-palette.mjs` (from front/) rewrites both copies, and
 * src/lib/theme/palette.test.ts fails while either is stale.
 *
 * Beside the colours, `shape` carries the non-colour tokens a copy mirrors
 * (the MCP cards: back/app/mcp/widgets/build.py): the heading weight and the
 * corner radius, as globals.css :root sets them. Fonts are not here: the
 * site's are webfont variables a card's CSP (no font-src) cannot load.
 */

/** `<selector> {` at column 0: the top-level token blocks, not the @layer ones. */
const blockOf = (css, selector) => {
  const escaped = selector.replace(/[.*+?^$()|[\]\\]/g, "\\$&");
  const head = new RegExp(`^${escaped}\\s*\\{`, "m");
  const at = css.search(head);
  if (at < 0) throw new Error(`globals.css: no top-level "${selector} {" block`);
  const body = css.slice(css.indexOf("{", at) + 1, css.indexOf("\n}", at));
  const out = {};
  for (const [, name, value] of body.matchAll(/--([a-z0-9-]+)\s*:\s*([^;]+);/gi)) {
    out[name] = value.trim();
  }
  return out;
};

const HEX = /^#[0-9a-f]{6}$/i;
const VAR = /^var\(--([a-z0-9-]+)\)$/i;

/** The non-colour :root tokens the generated copy carries, verbatim. */
export const SHAPE_TOKENS = ["weight-display", "radius"];

/** Each scheme's colour tokens, `var(--x)` resolved; dark inherits what it does not set. */
export function parseThemePalette(css) {
  const clean = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const light = blockOf(clean, ":root, .light");
  const dark = { ...light, ...blockOf(clean, ".dark") };
  const resolve = (scheme, name, seen = []) => {
    const value = scheme[name];
    if (value === undefined || seen.includes(name)) return undefined;
    if (HEX.test(value)) return value.toLowerCase();
    const ref = value.match(VAR);
    return ref ? resolve(scheme, ref[1], [...seen, name]) : undefined;
  };
  const colours = (scheme) =>
    Object.fromEntries(
      Object.keys(scheme)
        .sort()
        .map((name) => [name, resolve(scheme, name)])
        .filter(([, hex]) => hex),
    );
  return { light: colours(light), dark: colours(dark) };
}

/** The `shape` section: each SHAPE_TOKENS value as :root sets it. */
export function parseThemeShape(css) {
  const root = blockOf(css.replace(/\/\*[\s\S]*?\*\//g, ""), ":root, .light");
  return Object.fromEntries(
    SHAPE_TOKENS.map((name) => {
      if (root[name] === undefined) throw new Error(`globals.css :root sets no --${name}`);
      return [name, root[name]];
    }),
  );
}

/** The generated file's exact text. */
export function themePaletteJson(css) {
  const palette = parseThemePalette(css);
  return `${JSON.stringify(
    {
      _source:
        "Generated from front/src/app/globals.css by `node scripts/gen-theme-palette.mjs` (in front/). Never edit by hand.",
      ...palette,
      shape: parseThemeShape(css),
    },
    null,
    2,
  )}\n`;
}
