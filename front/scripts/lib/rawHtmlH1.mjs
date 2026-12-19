/**
 * The `<h1>`-inside-`<main>` rule, read off the RAW served bytes.
 *
 * WHY THIS EXISTS (mechanism):
 * every heading assertion we had read the *hydrated* DOM — `getByRole("heading",
 * { level: 1 })` in Playwright, `getByRole` in jsdom. React 19 streams a
 * resolved Suspense boundary into a trailing `<div hidden id="S:N">` at the end
 * of `<body>` and only *moves* those nodes into place from a
 * `requestAnimationFrame` callback. So a page whose only `<h1>` was inside a
 * Suspense boundary served its `<h1>` AFTER `</main>` — invisible to every
 * non-executing crawler — and passed every test we had, because by the time the
 * browser was asked, the node had been moved into `<main>`, so such a page
 * passes CI unless something reads the raw HTML.
 *
 * The only reader that can see it is one that never executes JavaScript and
 * looks at BYTE POSITION. Hence: regexes over the response body, on purpose. A
 * DOM parser is a renderer, and a renderer is exactly the layer we are trying to
 * see past.
 *
 * `checkH1InMain` is deliberately identical in semantics to reader A of
 * (the nightly SEO
 * sentinel). The two instruments must agree; if you change one, change both.
 * `maskComments` below is the twin of that reader's own, byte for byte — it was
 * added there first and the pair DISAGREED until it
 * landed here. Its ten fixtures are mirrored in
 * `cloud/test/seo/rawHtmlH1.test.ts`, which is the only thing that can see the
 * two drift again.
 */

/**
 * @typedef {object} H1Reading
 * @property {boolean} hasMain    a `<main …>` open tag was served
 * @property {number}  h1Count    how many `<h1` open tags the document carries
 * @property {number}  h1InMain   how many of them fall between `<main>` and the last `</main>`
 * @property {boolean} ok         exactly one `<h1>`, and it is inside `<main>`
 * @property {string|null} reason why it failed, in one line, or null when ok
 */

/**
 * Blank out every comment, LENGTH-PRESERVING, before anything is scanned.
 *
 * WHY (ported verbatim from reader A of):
 * this reader is byte offsets over raw bytes, and a comment is bytes. So
 * `<!-- <h1>Old hero</h1> -->` counted as an `<h1>`, and it broke BOTH ways:
 *   FALSE POSITIVE — one real `<h1>` in `<main>` plus a commented-out old
 *     heading read as `h1Count: 2`, i.e. the gate reds a page that is fine.
 *   FALSE NEGATIVE — `<main><!-- <h1>Hero</h1> --></main>` read as
 *     `h1Count: 1, h1InMain: 1`, **ok**, while a crawler sees no heading at
 *     all; and `<!-- <main> -->` read as `hasMain: true` on a page that serves
 *     no landmark.
 * The false negative is the one that matters: this check exists to catch an
 * `<h1>` a non-executing crawler cannot see, and a comment made it
 * blind to exactly that.
 *
 * Spaces, not removal: `checkH1InMain` compares `<h1` offsets against the
 * `<main>` … `</main>` window, so the mask must not move a single byte.
 *
 * ONLY A **TERMINATED** COMMENT IS MASKED, and that is a decision, not an
 * oversight. HTML5 gives a comment three closers, so all three are here:
 * `-->`, `--!>`, and the empty `<!-->`. An UNTERMINATED `<!--` is deliberately
 * left alone. A regex cannot tell document context from `<script>`/`<style>`
 * raw text or an attribute value, and in those places a literal `<!--` opens no
 * comment in any browser — so masking to EOF turned healthy pages (a `<script>`
 * string, a `data-` attribute, a JSON-LD string, a JS regex literal) into three
 * hard defects at once: no `<main>` + `h1Count: 0` + `h1InMain: 0`. Do not
 * "fix" it. The residual gap — a genuinely unterminated comment in document
 * context, which hides the rest of the page from a crawler — is covered by the
 * other reader, `onpage_snapshot.py`, which parses with `html.parser`.
 *
 * One honest limit: the mask cannot create an element, but in malformed markup
 * it CAN complete the token this reader matches on — `<h1<!--x-->>` masks to
 * `<h1       >`, which then matches `<h1[\s>]` where the raw bytes did not.
 * Pathological, unreachable on a Next.js render, recorded so the next reader
 * does not rediscover it as a bug.
 *
 * @param {string} html raw response body
 * @returns {string} the same bytes, every terminated comment replaced by spaces
 */
export function maskComments(html) {
  return html.replace(/<!-->|<!--[\s\S]*?--!?>/g, (m) => " ".repeat(m.length));
}

/**
 * Count `<h1>` open tags and locate them relative to `<main>` … `</main>`.
 *
 * `lastIndexOf("</main>")` rather than the first close: it spans the widest
 * possible main region, so a nested `</main>` can never shrink the window and
 * turn a healthy page red. A page with no `<main>` scores `h1InMain: 0`, which
 * is the honest answer — a heading outside any landmark is the defect.
 *
 * @param {string} rawHtml raw response body, never `page.content()`
 * @returns {H1Reading}
 */
export function checkH1InMain(rawHtml) {
  // Comments are not markup. Length-preserving, so every offset below still
  // indexes the raw bytes.
  const html = maskComments(rawHtml);
  const mainOpen = html.search(/<main[\s>]/i);
  const mainClose = html.toLowerCase().lastIndexOf("</main>");
  const h1At = [...html.matchAll(/<h1[\s>]/gi)].map((m) => m.index);
  const hasMain = mainOpen >= 0 && mainClose > mainOpen;
  const h1InMain = hasMain
    ? h1At.filter((i) => i > mainOpen && i < mainClose).length
    : 0;

  let reason = null;
  if (!hasMain) reason = "no <main> element in the served HTML";
  else if (h1At.length === 0) reason = "no <h1> in the served HTML";
  else if (h1At.length > 1) reason = `${h1At.length} <h1> elements in the served HTML, expected exactly 1`;
  else if (h1InMain !== 1) {
    reason =
      "the only <h1> is served OUTSIDE <main> — a non-executing crawler never sees it. " +
      "The usual cause is a Suspense boundary: React streams its content into a trailing " +
      '<div hidden id="S:N"> after </main> and moves it in from requestAnimationFrame (S-080). ' +
      "Render what a crawler must see in the page shell, outside <Suspense>.";
  }

  return { hasMain, h1Count: h1At.length, h1InMain, ok: reason === null, reason };
}

/** `<loc>` values of a sitemap.xml body, as absolute URLs. */
export function parseSitemapLocs(xml) {
  return [...xml.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1].trim());
}

/** `https://postory.io/features/x` → `/features/x`; the bare origin → `/`. */
export function pathOfLoc(loc, siteUrl = "https://postory.io") {
  const path = loc.startsWith(siteUrl) ? loc.slice(siteUrl.length) : loc;
  return path === "" ? "/" : path;
}

/**
 * The text of a top-level `… = [` / `… = {` block, up to its own
 * column-0 closer. Column-0 is what makes this safe on a block full of
 * comments and nested quotes: nothing inside these two declarations is
 * indented to column 0.
 */
function blockBody(source, opener, closer) {
  const start = source.indexOf(opener);
  if (start < 0) return null;
  const end = source.indexOf(`\n${closer}`, start);
  return end < 0 ? null : source.slice(start + opener.length, end);
}

/** Every `"…"` element of an array literal. */
function arrayStrings(source, opener) {
  const body = blockBody(source, opener, "]");
  return body === null ? null : [...body.matchAll(/"([^"]+)"/g)].map((m) => m[1]);
}

/** Every `"…":` key of an object literal — keys only, never the values. */
function objectKeys(source, opener) {
  const body = blockBody(source, opener, "}");
  return body === null ? null : [...body.matchAll(/"([^"]+)"\s*:/g)].map((m) => m[1]);
}

/**
 * The code-derived public routes, read out of `src/app/(cloud)/sitemap.ts`.
 *
 * Read from SOURCE rather than restated here, and cross-checked in
 * `cloud/test/seo/rawHtmlH1.test.ts` against the module's real exports — the same
 * reason `e2e/utils/sitemap.ts` reads the served artefact instead of listing
 * pages: a hand-kept second list is a list that goes stale in silence, and this
 * check is worthless the day it stops covering a page.
 *
 * DB-derived URLs (`/blog/<slug>`, `/blog/tag/<slug>`) are NOT here — they exist
 * only at runtime. They are picked up from the served sitemap when one is
 * available; see `check-h1-in-main.mjs`.
 *
 * Throws rather than returning a short list: a regex that silently stopped
 * matching would quietly shrink the sweep, which is the failure mode this whole
 * task exists to remove.
 *
 * @param {string} source contents of `front/src/app/(cloud)/sitemap.ts`
 * @returns {string[]} sorted, de-duplicated public paths
 */
export function publicRoutesFromSitemapSource(source) {
  const statics = objectKeys(source, "PAGE_LAST_MODIFIED: Record<string, string> = {");
  const features = arrayStrings(source, "INDEXED_FEATURE_SLUGS = [");
  const alternatives = arrayStrings(source, "ALTERNATIVE_SLUGS = [");

  for (const [name, value] of [
    ["PAGE_LAST_MODIFIED", statics],
    ["INDEXED_FEATURE_SLUGS", features],
    ["ALTERNATIVE_SLUGS", alternatives],
  ]) {
    if (!value || value.length === 0) {
      throw new Error(
        `rawHtmlH1: could not read ${name} out of src/app/(cloud)/sitemap.ts. ` +
          "The sitemap is the source of truth for the public page list — fix this parser " +
          "(scripts/lib/rawHtmlH1.mjs) rather than hardcoding a list that will go stale.",
      );
    }
  }

  // `PAGE_LAST_MODIFIED` keys are already paths; the two slug arrays are not.
  const paths = [
    ...statics,
    ...features.map((slug) => `/features/${slug}`),
    ...alternatives.map((slug) => `/alternatives/${slug}`),
  ];
  return [...new Set(paths)].sort();
}
