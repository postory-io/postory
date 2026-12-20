/**
 * A ratchet on English text that skips react-intl (the Learn step).
 *
 * `catalogue.test.ts` and `callSites.test.ts` see the catalogue and the
 * `formatMessage` call sites; neither sees a JSX literal, so a hard-coded
 * `<Button>Save</Button>` or `aria-label="Close"` ships green and a Spanish or German
 * user meets English.
 *
 * What it counts, per file: JSX text with a Latin letter, string literals given
 * as JSX children (`{"…"}`, `{ok ? "Yes" : "No"}`), and string values of
 * aria-label / title / placeholder / alt / label. It skips brand and product
 * names (BRAND_TOKENS), handles, URLs, code (`<code>`, `<pre>`, `<kbd>`) and
 * everything inside `<FormattedMessage>`. The scan is an AST walk with the
 * TypeScript compiler, never a regex over JSX. Text that goes through a call —
 * `intl.formatMessage(…)`, the public site's `t("…")` / `rich("…")` / `tx(…)`
 * (`siteText()` on the server, `useSiteText()` in the browser) — is translated and
 * is no literal: the scan does not enter calls.
 *
 * Which files: every non-test `.tsx` reachable through imports from a route under
 * `app/[lang]`. Every route is drawn in the reader's language (the app by its
 * cookie, the public pages by their URL), so a route is in scope unless it is
 * English by design: the roots `edition/publicRoots.ts` keeps English (ENGLISH_ROOTS)
 * and ENGLISH_ROUTES, each with its reason. A component a public page shares with
 * the app is reached from the app and counted.
 *
 * The ratchet: each file's count is compared with hardcodedLiterals.baseline.json.
 * Above its baseline (or any literal in a file the baseline lacks) fails; at or
 * below passes, so a sweep only ever lowers counts and never has to touch the
 * baseline. To fix a failure, move the text into en.json (es.json and de.json
 * follow by `node scripts/i18n.mjs`) and render it through react-intl, or for a
 * public page through `siteText()` / `useSiteText()` (frontend.md → i18n). To lower
 * the baseline after a sweep:
 *
 *   UPDATE_LITERAL_BASELINE=1 npx vitest run src/locales/hardcodedLiterals.test.ts
 */
import { existsSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import ts from "typescript";

import { describe, expect, it } from "vitest";

import { plainRel, ROOTS } from "@/test/support/tree";
import { ENGLISH_ROOTS } from "@/edition/publicRoots";

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = resolve(HERE, "..");
const APP = join(SRC, "app");
const BASELINE_PATH = join(HERE, "hardcodedLiterals.baseline.json");

/**
 * Routes (paths under `src/app/[lang]`: a top directory, or a deeper directory or page
 * file) that are English by design; their files are scan entries no more. A file
 * they import is still counted when an in-scope route reaches it too. The public
 * pages kept in English are `ENGLISH_ROOTS` of `edition/publicRoots.ts`; every other
 * public page is translated and in scope.
 */
const ENGLISH_ROUTES: Record<string, string> = {
  admin: "admin console — staff only, English",
  dev: "developer tools, not shipped to users",
  "ui-kit": "component showcase for developers",
  "opengraph-image.tsx": "social preview image, read by crawlers",
  "twitter-image.tsx": "social preview image, read by crawlers",
  sitemap: "sitemap, read by crawlers",
  ...Object.fromEntries(ENGLISH_ROOTS.map((root) => [root, "public page kept in English (edition/publicRoots.ts)"])),
};

/** Names that read the same in every language: platforms, products, companies. */
const BRAND_TOKENS = [
  "Postory",
  "ostory", // the logo's wordmark after its P glyph
  "Q", // the FAQ marker letter, not a word
  "P", // the logo's sr-only P behind its glyph: the name reads "Postory" as text (Logo.tsx)
  "X",
  "Twitter",
  "Threads",
  "Bluesky",
  "Discord",
  "Instagram",
  "Facebook",
  "LinkedIn",
  "TikTok",
  "YouTube",
  "Google",
  "Bing",
  "Apple",
  "Stripe",
  "PayPal",
  "Telegram",
  "Discord",
  "GitHub",
  "PostHog",
  "Buffer",
  "Hootsuite",
  "Taplio",
  "Typefully",
  "Hypefury",
  "ChatGPT",
  "OpenAI",
  "Claude",
  "Anthropic",
  "Grok",
  "xAI",
  "Gemini",
  "Perplexity",
  "Codex",
  "Cursor",
  "MCP",
  "OAuth",
  "API",
  "URL",
  "QR",
  "ID",
  "AI",
  "PNG",
  "JPG",
  "JPEG",
  "GIF",
  "MP4",
  "PDF",
  "CSV",
  "JSON",
  "px",
  "jpg",
];

/** Attributes whose string value a user reads or hears. */
const TEXT_ATTRIBUTES = new Set(["aria-label", "title", "placeholder", "alt", "label"]);

/** Elements whose content is not prose: react-intl's own, code samples, styles. */
const SKIPPED_ELEMENTS = new Set(["FormattedMessage", "code", "pre", "kbd", "samp", "style", "script"]);

const BRAND_RE = new RegExp(`(?<![\\p{L}\\p{N}_])(?:${BRAND_TOKENS.join("|")})(?![\\p{L}\\p{N}_])`, "gu");
const NOISE_RE = /&(?:[a-zA-Z]+|#\d+|#x[0-9a-fA-F]+);|https?:\/\/\S+|[\w.+-]+@[\w-]+\.[\w.]+|@[\w.]+|\b[\w-]+\.(?:com|ai|app|social|io|org|net)\b|\b\d[\d.,]*[KMB]\b/g;

/** The English a user would see, or null when the text carries none. */
function englishIn(text: string): string | null {
  const collapsed = text.replace(/\s+/g, " ").trim();
  if (!/[A-Za-z]/.test(collapsed)) return null;
  const rest = collapsed.replace(NOISE_RE, " ").replace(BRAND_RE, " ");
  return /[A-Za-z]/.test(rest) ? collapsed : null;
}

interface Literal {
  line: number;
  text: string;
}

function tagName(node: ts.JsxOpeningLikeElement): string {
  return node.tagName.getText();
}

/** String literals an expression can evaluate to, without entering calls. */
function stringsOf(expr: ts.Expression | undefined, out: ts.Node[] = []): ts.Node[] {
  if (!expr) return out;
  if (ts.isStringLiteral(expr) || ts.isNoSubstitutionTemplateLiteral(expr)) out.push(expr);
  else if (ts.isTemplateExpression(expr)) {
    out.push(expr.head, ...expr.templateSpans.map((span) => span.literal));
  } else if (ts.isParenthesizedExpression(expr)) stringsOf(expr.expression, out);
  else if (ts.isConditionalExpression(expr)) {
    stringsOf(expr.whenTrue, out);
    stringsOf(expr.whenFalse, out);
  } else if (ts.isBinaryExpression(expr)) {
    const op = expr.operatorToken.kind;
    if (op === ts.SyntaxKind.BarBarToken || op === ts.SyntaxKind.QuestionQuestionToken) {
      stringsOf(expr.left, out);
      stringsOf(expr.right, out);
    } else if (op === ts.SyntaxKind.AmpersandAmpersandToken) stringsOf(expr.right, out);
  }
  return out;
}

function literalText(node: ts.Node): string {
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return node.text;
  if (ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) return node.text;
  return node.getText();
}

function literalsIn(file: string, text: string): Literal[] {
  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: Literal[] = [];
  const add = (node: ts.Node, raw: string) => {
    const english = englishIn(raw);
    if (english === null) return;
    const { line } = source.getLineAndCharacterOfPosition(node.getStart(source));
    found.push({ line: line + 1, text: english });
  };
  const visit = (node: ts.Node): void => {
    if (ts.isJsxElement(node) && SKIPPED_ELEMENTS.has(tagName(node.openingElement))) return;
    if (ts.isJsxSelfClosingElement(node) && SKIPPED_ELEMENTS.has(tagName(node))) return;
    if (ts.isJsxText(node)) {
      add(node, node.text);
      return;
    }
    if (ts.isJsxExpression(node) && (ts.isJsxElement(node.parent) || ts.isJsxFragment(node.parent))) {
      for (const lit of stringsOf(node.expression)) add(lit, literalText(lit));
    }
    if (ts.isJsxAttribute(node) && TEXT_ATTRIBUTES.has(node.name.getText())) {
      const init = node.initializer;
      if (init && ts.isStringLiteral(init)) add(init, init.text);
      else if (init && ts.isJsxExpression(init)) {
        for (const lit of stringsOf(init.expression)) add(lit, literalText(lit));
      }
      return;
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
}

/** Every non-test source file under src, keyed by absolute path. */
function sourceFiles(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules" || entry.name === "test") continue;
      sourceFiles(path, out);
    } else if (/\.tsx?$/.test(entry.name) && !/\.(test|spec)\.tsx?$/.test(entry.name) && !entry.name.endsWith(".d.ts")) {
      out.push(path);
    }
  }
  return out;
}

const EXTENSIONS = [".tsx", ".ts", "/index.tsx", "/index.ts"];

function resolveImport(from: string, spec: string): string | null {
  if (spec.startsWith("@/")) return ROOTS.map((root) => fileAt(join(root, spec.slice(2)))).find(Boolean) ?? null;
  if (!spec.startsWith(".")) return null;
  return fileAt(resolve(dirname(from), spec));
}

/** The file an import without its extension names. */
function fileAt(base: string): string | null {
  if (/\.tsx?$/.test(base) && existsSync(base)) return base;
  for (const ext of EXTENSIONS) {
    const candidate = base + ext;
    if (existsSync(candidate) && statSync(candidate).isFile()) return candidate;
  }
  return null;
}

/** Module specifiers a file imports, re-exports or loads dynamically. */
function importsOf(file: string, text: string): string[] {
  const specs: string[] = [];
  const pre = ts.preProcessFile(text, true, true);
  for (const ref of pre.importedFiles) specs.push(ref.fileName);
  return specs.map((spec) => resolveImport(file, spec)).filter((path): path is string => path !== null);
}

function isEnglishRoute(file: string): boolean {
  if (!file.startsWith(APP + "/")) return false;
  const rel = plainRel(file).replace(/^app\/(\[lang\]\/)?/, "");
  return Object.keys(ENGLISH_ROUTES).some((route) => rel === route || rel.startsWith(`${route}/`));
}

interface Scan {
  counts: Record<string, number>;
  literals: Record<string, Literal[]>;
}

function scan(): Scan {
  const files = ROOTS.filter((root) => existsSync(root)).flatMap((root) => sourceFiles(root));
  const texts = new Map(files.map((file) => [file, readFileSync(file, "utf8")]));
  const entries = files.filter((file) => file.startsWith(APP + "/") && !isEnglishRoute(file));
  const reached = new Set<string>();
  const stack = [...entries];
  while (stack.length) {
    const file = stack.pop()!;
    if (reached.has(file)) continue;
    reached.add(file);
    const text = texts.get(file);
    if (text === undefined) continue;
    for (const dep of importsOf(file, text)) if (!reached.has(dep)) stack.push(dep);
  }
  const counts: Record<string, number> = {};
  const literals: Record<string, Literal[]> = {};
  for (const file of [...reached].filter((f) => f.endsWith(".tsx") && texts.has(f)).sort()) {
    const found = literalsIn(file, texts.get(file)!);
    if (found.length === 0) continue;
    const key = plainRel(file);
    counts[key] = found.length;
    literals[key] = found;
  }
  return { counts, literals };
}

describe("hard-coded English in the app and the translated public pages (ratchet)", () => {
  const { counts, literals } = scan();

  it("no file has more literals that skip react-intl than its baseline", () => {
    if (process.env.UPDATE_LITERAL_BASELINE === "1") {
      writeFileSync(BASELINE_PATH, JSON.stringify(counts, null, 2) + "\n");
      return;
    }
    const baseline = JSON.parse(readFileSync(BASELINE_PATH, "utf8")) as Record<string, number>;
    const over = Object.entries(counts)
      .filter(([file, count]) => count > (baseline[file] ?? 0))
      .map(([file, count]) => {
        const lines = literals[file].map((lit) => `    ${file}:${lit.line}  ${JSON.stringify(lit.text)}`).join("\n");
        return `  ${file}: ${count} literals, baseline ${baseline[file] ?? 0}\n${lines}`;
      });
    expect(
      over,
      over.length === 0
        ? ""
        : "Hard-coded English an es or de user would see (the new ones are among these):\n" +
            over.join("\n") +
            "\nMove each new text into locales/en.json and render it through react-intl " +
            "(<FormattedMessage> or intl.formatMessage), or on a public page through siteText()/useSiteText(). " +
            "A brand name it should skip goes " +
            "into BRAND_TOKENS; a route that is English by design into ENGLISH_ROUTES with its reason.",
    ).toEqual([]);
  });
});
