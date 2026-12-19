/**
 * The contract between the source and the catalogue.
 *
 * react-intl resolves an id against `en.json` FIRST and only falls back to the
 * inline `defaultMessage` when the catalogue has no entry. So once a key exists,
 * editing the component's `defaultMessage` changes nothing a user sees — the two
 * can drift apart silently and forever. That is bug F22, and this file is the
 * only mechanism in the repo that can see it.
 *
 * The scan is an AST walk, not a regex: `values={{ a, b }}` and multi-line
 * attributes are the interesting cases and a regex gets them wrong.
 */
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { parse, TYPE, type MessageFormatElement } from "@formatjs/icu-messageformat-parser";
import ts from "typescript";
import { describe, expect, it } from "vitest";

import { ROOTS } from "@/test/support/tree";

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = resolve(HERE, "..");

const en = JSON.parse(readFileSync(resolve(HERE, "en.json"), "utf8")) as Record<string, string>;

interface Values {
  keys: string[];
  /** A spread or computed key: the set cannot be known statically. */
  dynamic: boolean;
}

interface CallSite {
  id: string;
  defaultMessage: string;
  where: string;
  values?: Values;
}

/** Source files a user-visible message can live in. Tests and the catalogue are not source. */
function sourceFiles(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules" || entry.name === "locales" || entry.name === "test") continue;
      sourceFiles(path, out);
    } else if (/\.tsx?$/.test(entry.name) && !/\.(test|spec)\.tsx?$/.test(entry.name)) {
      out.push(path);
    }
  }
  return out;
}

/**
 * Read every source file exactly once — the `front` container serves `src/` over
 * a bind mount, where a second pass over 690 files costs more than the parsing.
 */
const SOURCES = ROOTS.filter((root) => existsSync(root)).flatMap((root) => sourceFiles(root)).map((file) => ({ file, text: readFileSync(file, "utf8") }));

/**
 * Every dotted token in the app (`calendar.weekday.mon`, `intl.formatMessage`, …).
 * An id assembled at runtime — `` `calendar.weekday.${day}` `` — never appears as a
 * whole key, so "referenced" has to be a text question, not an AST one.
 */
const DOTTED_TOKENS = new Set(
  SOURCES.flatMap(({ text }) => text.match(/[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+/g) ?? []),
);

/**
 * Hooks that hand back a `t(id, defaultMessage)` which PREFIXES the id before it
 * reaches react-intl (`useDashboardIntl` → `dashboard.<id>`).
 *
 * Without this the scan sees `t("shield.run", "Run Deep Scan now")` and never
 * connects it to `dashboard.shield.run`, so an entire namespace reads as dead:
 * the orphan ratchet below counted 282 live dashboard keys as unreferenced.
 * `prefixedTranslatorsAreDeclared` keeps this map honest against the source.
 */
const PREFIXED_TRANSLATORS: Record<string, string> = {
  useDashboardIntl: "dashboard.",
};

/**
 * The same translator handed to a pure module as a parameter
 * (`attentionItems(summary, opts, t: DashboardTranslate)`). Home builds its
 * rows in plain `.ts` files so they can be tested without rendering; without
 * this binding their ids were invisible here, so their keys could never enter
 * the catalogue without reading as orphans.
 */
const PREFIXED_TRANSLATOR_TYPES: Record<string, string> = {
  DashboardTranslate: "dashboard.",
};

function stringOf(node: ts.Node | undefined): string | undefined {
  if (!node) return undefined;
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return node.text;
  if (ts.isJsxExpression(node) && node.expression) return stringOf(node.expression);
  if (ts.isParenthesizedExpression(node)) return stringOf(node.expression);
  return undefined;
}

function valuesOf(node: ts.Node | undefined): Values | undefined {
  if (!node) return undefined;
  if (ts.isJsxExpression(node) && node.expression) return valuesOf(node.expression);
  if (!ts.isObjectLiteralExpression(node)) return { keys: [], dynamic: true };
  const keys: string[] = [];
  let dynamic = false;
  for (const prop of node.properties) {
    const name = prop.name;
    if (ts.isSpreadAssignment(prop) || !name) {
      dynamic = true;
    } else if (ts.isIdentifier(name) || ts.isStringLiteral(name)) {
      keys.push(name.text);
    } else {
      dynamic = true;
    }
  }
  return { keys, dynamic };
}

/**
 * Every statically known message descriptor in the app, plus every
 * `formatMessage(...)` call whose id is computed at runtime.
 *
 * Three shapes carry a message today and all three are user-visible:
 *   <FormattedMessage id defaultMessage values/>,
 *   any `{ id: "…", defaultMessage: "…" }` literal (formatMessage arg, or a
 *   lookup table indexed at runtime such as PeriodPicker's LABEL_DEFS),
 *   and the local `t("id", "default")` wrapper two components define.
 */
function scan(): { sites: CallSite[]; dynamicIds: string[]; noDefault: string[] } {
  const sites: CallSite[] = [];
  const dynamicIds: string[] = [];
  const noDefault: string[] = [];

  for (const { file, text } of SOURCES) {
    // A component driven by a prefixing translator never writes the word
    // "defaultMessage" — it passes the fallback positionally — so the cheap
    // skip has to let those files through or the whole namespace goes unseen.
    if (
      !text.includes("defaultMessage") &&
      !Object.keys(PREFIXED_TRANSLATORS).some((hook) => text.includes(hook))
    ) {
      continue;
    }
    const source = ts.createSourceFile(
      file,
      text,
      ts.ScriptTarget.Latest,
      true,
      file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
    );
    const hasTWrapper = /formatMessage\(\{\s*id,\s*defaultMessage\s*\}\)/.test(text);
    // `const t = useDashboardIntl()` — the local name is whatever the component
    // chose, so bind it here rather than assuming `t`.
    const prefixOfLocal = new Map<string, string>();
    for (const [hook, prefix] of Object.entries(PREFIXED_TRANSLATORS)) {
      if (!text.includes(hook)) continue;
      for (const match of text.matchAll(
        new RegExp(String.raw`\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*` + hook + String.raw`\s*\(`, "g"),
      )) {
        prefixOfLocal.set(match[1], prefix);
      }
    }
    for (const [type, prefix] of Object.entries(PREFIXED_TRANSLATOR_TYPES)) {
      if (!text.includes(type)) continue;
      for (const match of text.matchAll(
        new RegExp(String.raw`[(,]\s*([A-Za-z_$][\w$]*)\??\s*:\s*` + type + String.raw`\b`, "g"),
      )) {
        prefixOfLocal.set(match[1], prefix);
      }
    }
    const at = (node: ts.Node) =>
      `${relative(SRC, file)}:${source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1}`;

    const visit = (node: ts.Node): void => {
      if (ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) {
        if (node.tagName.getText(source) === "FormattedMessage") {
          const attrs: Record<string, ts.Node | undefined> = {};
          for (const attr of node.attributes.properties) {
            if (ts.isJsxAttribute(attr) && ts.isIdentifier(attr.name)) attrs[attr.name.text] = attr.initializer;
          }
          const id = stringOf(attrs.id);
          const defaultMessage = stringOf(attrs.defaultMessage);
          if (id === undefined) dynamicIds.push(at(node));
          if (attrs.defaultMessage === undefined) noDefault.push(at(node));
          if (id !== undefined && defaultMessage !== undefined) {
            sites.push({ id, defaultMessage, where: at(node), values: valuesOf(attrs.values) });
          }
        }
      }

      if (ts.isObjectLiteralExpression(node)) {
        let id: string | undefined;
        let defaultMessage: string | undefined;
        // A descriptor that carries its own values (a chat chip's `ChipText`).
        let ownValues: ts.Expression | undefined;
        for (const prop of node.properties) {
          if (!ts.isPropertyAssignment(prop)) continue;
          const name = ts.isIdentifier(prop.name) || ts.isStringLiteral(prop.name) ? prop.name.text : null;
          if (name === "id") id = stringOf(prop.initializer);
          if (name === "defaultMessage") defaultMessage = stringOf(prop.initializer);
          if (name === "values") ownValues = prop.initializer;
        }
        if (id !== undefined && defaultMessage !== undefined) {
          // `formatMessage(cond ? {…} : {…}, values)`: either descriptor takes the call's values.
          let argument: ts.Node = node;
          while (ts.isConditionalExpression(argument.parent) || ts.isParenthesizedExpression(argument.parent)) {
            argument = argument.parent;
          }
          const parent = argument.parent;
          const values = ownValues
            ? valuesOf(ownValues)
            : ts.isCallExpression(parent) && parent.arguments[0] === argument
              ? valuesOf(parent.arguments[1])
              : undefined;
          sites.push({ id, defaultMessage, where: at(node), values });
        }
      }

      if (ts.isCallExpression(node)) {
        const callee = node.expression.getText(source);
        if (/(^|\.)formatMessage$/.test(callee)) {
          const [descriptor] = node.arguments;
          if (descriptor && ts.isObjectLiteralExpression(descriptor)) {
            const named = (key: string) =>
              descriptor.properties.some(
                (prop) =>
                  prop.name !== undefined &&
                  (ts.isIdentifier(prop.name) || ts.isStringLiteral(prop.name)) &&
                  prop.name.text === key,
              );
            if (!named("defaultMessage")) noDefault.push(at(node));
            const idProp = descriptor.properties.find(
              (prop) => prop.name !== undefined && ts.isIdentifier(prop.name) && prop.name.text === "id",
            );
            if (!idProp || !ts.isPropertyAssignment(idProp) || stringOf(idProp.initializer) === undefined) {
              dynamicIds.push(at(node));
            }
          }
        }
        const prefix = prefixOfLocal.get(callee);
        if (prefix !== undefined && node.arguments.length >= 2) {
          const id = stringOf(node.arguments[0]);
          const defaultMessage = stringOf(node.arguments[1]);
          if (id !== undefined && defaultMessage !== undefined) {
            sites.push({
              id: prefix + id,
              defaultMessage,
              where: at(node),
              values: valuesOf(node.arguments[2]),
            });
          }
        } else if (hasTWrapper && callee === "t" && node.arguments.length >= 2) {
          const id = stringOf(node.arguments[0]);
          const defaultMessage = stringOf(node.arguments[1]);
          if (id !== undefined && defaultMessage !== undefined) {
            sites.push({ id, defaultMessage, where: at(node), values: valuesOf(node.arguments[2]) });
          }
        }
      }

      ts.forEachChild(node, visit);
    };
    visit(source);
  }

  return { sites, dynamicIds, noDefault };
}

const { sites, dynamicIds, noDefault } = scan();

function placeholdersOf(message: string): string[] {
  const names = new Set<string>();
  const walk = (elements: MessageFormatElement[]): void => {
    for (const el of elements) {
      if (el.type === TYPE.literal || el.type === TYPE.pound) continue;
      if (el.type !== TYPE.tag) names.add(el.value);
      if (el.type === TYPE.plural || el.type === TYPE.select) {
        for (const option of Object.values(el.options)) walk(option.value);
      }
      if (el.type === TYPE.tag) walk(el.children);
    }
  };
  walk(parse(message));
  return [...names];
}

/** Every rich-text tag NAME a message uses (`<b>…</b>` → `b`), nested ones too. */
function tagsOf(message: string): string[] {
  const names = new Set<string>();
  const walk = (elements: MessageFormatElement[]): void => {
    for (const el of elements) {
      if (el.type === TYPE.tag) {
        names.add(el.value);
        walk(el.children);
      }
      if (el.type === TYPE.plural || el.type === TYPE.select) {
        for (const option of Object.values(el.options)) walk(option.value);
      }
    }
  };
  walk(parse(message));
  return [...names];
}

describe("the scan itself", () => {
  it("finds the message call sites it is supposed to police", () => {
    expect(sites.length).toBeGreaterThan(200);
    expect(new Set(sites.map((site) => site.id)).size).toBeGreaterThan(200);
  });
});

describe("every id resolves to a message", () => {
  it("has an en.json entry for every statically known id", () => {
    const missing = [...new Set(sites.filter((site) => !(site.id in en)).map((site) => site.id))].sort();

    expect(missing).toEqual([]);
  });

  /**
   * The only way a raw id can reach a user is a call site with neither a
   * catalogue entry nor a `defaultMessage` — which is exactly what the six
   * runtime-computed ids (`st.labelKey`, `LABEL_DEFS[k].id`, …) would be if
   * someone dropped the default while refactoring.
   */
  it("passes a defaultMessage at every call site, including the runtime-computed ids", () => {
    expect(noDefault).toEqual([]);
    expect(dynamicIds.length).toBeGreaterThan(0);
  });
});

describe("catalogue vs defaultMessage", () => {
  /**
   * The catalogue WINS, so a mismatch means the string in the component is
   * decoration and the user reads the other one — silently, forever.
   *
   * No allowlist: the two drifts this scan found beyond F22
   * (`feedback.modal.description`, `feedback.message.placeholder`, both reached
   * through a local `t()` wrapper) were synced to their component defaults
   * rather than pinned.
   */
  it("keeps en.json byte-identical to the inline defaultMessage", () => {
    const drifted = sites
      .filter((site) => site.id in en && en[site.id] !== site.defaultMessage)
      .map((site) => site.id);

    expect([...new Set(drifted)].sort()).toEqual([]);
  });
});

describe("placeholders at the call site", () => {
  // A message rendered without a required value throws FORMAT_ERROR, and
  // IntlProvider rethrows it: the page goes to the error boundary.
  it("passes a value for every placeholder the rendered message needs", () => {
    const failures: string[] = [];
    for (const site of sites) {
      const message = en[site.id] ?? site.defaultMessage;
      const needed = placeholdersOf(message);
      if (needed.length === 0) continue;
      if (!site.values) {
        failures.push(`${site.where} ${site.id}: needs {${needed}} and passes no values`);
        continue;
      }
      if (site.values.dynamic) continue;
      const missing = needed.filter((name) => !site.values!.keys.includes(name));
      if (missing.length > 0) failures.push(`${site.where} ${site.id}: missing {${missing}}`);
    }

    expect(failures).toEqual([]);
  });
});

describe("rich text at the call site", () => {
  /**
   * `<b>bold</b>` in a message needs the call site to pass a `b` tag
   * function; without one intl-messageformat throws and IntlProvider rethrows,
   * so the page goes to the error boundary.
   */
  it("passes a tag function for every rich-text tag the rendered message uses", () => {
    const failures: string[] = [];
    for (const site of sites) {
      const tags = tagsOf(en[site.id] ?? site.defaultMessage);
      if (tags.length === 0) continue;
      if (!site.values) {
        failures.push(`${site.where} ${site.id}: needs tag functions <${tags}> and passes no values`);
        continue;
      }
      if (site.values.dynamic) continue;
      const missing = tags.filter((name) => !site.values!.keys.includes(name));
      if (missing.length > 0) failures.push(`${site.where} ${site.id}: missing tag functions <${missing}>`);
    }

    expect(failures).toEqual([]);
  });

  // A tagged message reached only through a runtime-computed id is invisible to
  // the check above, so it must have at least one statically known call site.
  it("renders every rich-text catalogue message from a call site the scan can see", () => {
    const seen = new Set(sites.map((site) => site.id));
    const unseen = Object.entries(en)
      .filter(([key, value]) => tagsOf(value).length > 0 && !seen.has(key))
      .map(([key]) => key);

    expect(unseen).toEqual([]);
  });
});

describe("orphan keys", () => {
  /**
   * A ratchet: the dead set may shrink, never grow. A key in `en.json`
   * that no source file names is either a typo in the id or a component that was
   * never wired up.
   *
   * 2026-08-26: the ceiling was 260, and the dashboard rebuild pushed the count
   * to 542 — 187 of which were live keys the scan simply could not see, because
   * `useDashboardIntl` prefixes the id (`PREFIXED_TRANSLATORS` above closes
   * that). The 352 that were really dead — the retired planner list/upcoming
   * views, the old dashboard cards — were deleted from BOTH catalogues in the
   * same commit. The frontend cleanup removed the final seven unused keys in
   * 2026-10-31; the dead set is now empty.
   */
  const ORPHAN_CEILING = 0;

  it("adds no new unreferenced catalogue key", () => {
    const used = new Set(sites.map((site) => site.id));
    const orphans = Object.keys(en).filter((key) => !used.has(key) && !DOTTED_TOKENS.has(key));

    expect(orphans.length, `orphans: ${orphans.join(", ")}`).toBeLessThanOrEqual(ORPHAN_CEILING);
  });
});
