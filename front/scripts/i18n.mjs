#!/usr/bin/env node
/**
 * The translation desk for the site and the app: what is still to translate, putting
 * finished lines in, and one quick check. No test runs any of this.
 *
 *   node scripts/i18n.mjs todo app es [--from 1 --to 400] > app.es.txt     keys of en.json with no Spanish
 *   node scripts/i18n.mjs todo <area> es > home.es.txt                     the site's lines (areas: cloud/locales/site/areas.mjs)
 *   node scripts/i18n.mjs put <app|area> es done.txt --todo home.es.txt    lines "12|translation" into the JSON
 *   node scripts/i18n.mjs public                                           locales/public: what a public page loads, the app's lines and the site's
 *   node scripts/i18n.mjs check                                            key names, placeholders, tags, plurals; what is missing
 *
 * A todo line is `12|English` (the app's: `12|key|English`); a done line is `12|translation`.
 * A line break inside a text is written \n. A number is its todo file's, so put takes that file.
 * `<area>:client` is the lines an area's client components draw; they go to a client file
 * (ui.json, tools-ui.json), the only ones a browser loads.
 * A line another language has and this one lacks is asked for too: a sentence the code
 * builds from a price is in no source file as it stands.
 * A line that is the same in every language (a command, a document's title, a product's name)
 * goes to scripts/i18n.keep.txt, one per line, and is asked for no more.
 */
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { parse, TYPE } from "@formatjs/icu-messageformat-parser";
import ts from "typescript";

import { aliased, CLOUD_GROUP, routeDirs } from "./lib/frontTree.mjs";

const FRONT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const LOCALES = join(FRONT, "src/locales");
/** Every language but English, as lib/i18n/config.ts lists them. */
const LANGS = [...readFileSync(join(FRONT, "src/lib/i18n/config.ts"), "utf8").match(/LOCALES = \[([\s\S]*?)\] as const/)[1].matchAll(/"(\w+)"/g)].map((m) => m[1]).filter((lang) => lang !== "en");
const PAGES = "src/app/[lang]";

/** The site's languages are the cloud edition's; without them there is no site to translate, only the app. */
const SITE = join(FRONT, "cloud/locales/site");
const { AREAS } = existsSync(SITE) ? await import(join(SITE, "areas.mjs")) : { AREAS: {} };
const KEPT = new Set(readFileSync(join(FRONT, "scripts/i18n.keep.txt"), "utf8").split("\n").filter(Boolean).map((line) => line.replace(/\\n/g, "\n")));
const clientFile = (area) => (area === "chrome" ? "chrome" : area.startsWith("tools") ? "tools-ui" : "ui");

/** Fields that are never copy: lib/i18n/siteText.ts CODE_KEYS, and JSON-LD's and JSX's own. */
const CODE_KEYS = new Set([
  "id", "key", "slug", "kind", "href", "src", "slot", "ref", "signupRef", "canonical", "icon", "mark", "mode", "type",
  "platform", "network", "networks", "rowNetworks", "related", "brand", "className", "ratio", "placement", "code", "command", "tool",
  "@type", "@id", "applicationCategory", "applicationSubCategory", "operatingSystem", "priceCurrency", "availability", "url", "image", "ogImage", "rel", "target", "variant", "size", "viewBox", "d", "fill", "stroke",
  "strokeWidth", "style", "background", "color", "data-testid",
]);

/** App text that stays English: the API reference. */
const ENGLISH_KEYS = /^docs_api\./;

/** `area.name_in_snake_case`; the seven keys older than the convention stay as they are, and get no company. */
const KEY_NAME = /^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$/;
const OLD_KEYS = new Set(["confirmDeleteAll", "deleteAll", "deleteSelected", "markAllRead", "seeAll", "selectAll", "selectedCount"].map((name) => `notifications.${name}`));

const readJson = (path) => JSON.parse(readFileSync(path, "utf8"));
const writeJson = (path, data) => writeFileSync(path, `${JSON.stringify(data, null, 2)}\n`);
const toLine = (text) => text.replace(/\\/g, "\\\\").replace(/\n/g, "\\n");
const fromLine = (text) => text.replace(/\\(n|\\)/g, (_, c) => (c === "n" ? "\n" : "\\"));
const option = (name) => {
  const i = process.argv.indexOf(`--${name}`);
  return i < 0 ? undefined : process.argv[i + 1];
};

/** The files of a path of AREAS, in either tree and in a `(cloud)` group. */
const filesOf = (path) => [...new Set([path, path.replace(/^src\//, "cloud/"), path.replace(PAGES, `${PAGES}/${CLOUD_GROUP}`)])].flatMap(filesBelow);

function filesBelow(path) {
  const full = join(FRONT, path);
  if (!existsSync(full)) return [];
  if (statSync(full).isFile()) return [full];
  return readdirSync(full, { withFileTypes: true })
    .flatMap((entry) => filesBelow(relative(FRONT, join(full, entry.name))))
    .filter((file) => /\.tsx?$/.test(file) && !/\.(test|spec)\./.test(file));
}

/** `text-sm bg-black hover:bg-line`: more class names than words. */
const isClassList = (text) => {
  const bare = text.replace(/\[[^\]]*\]/g, "");
  const tokens = bare.trim().split(/\s+/);
  return !/\p{Lu}/u.test(bare) && tokens.filter((token) => /^[a-z!*&][a-z\d!*&-]*[-:][^\s,.;]*$/.test(token)).length * 2 >= tokens.length;
};

const isProse = (text) =>
  /\p{L}{2}/u.test(text) &&
  !/^\S+\.(jpe?g|png|webp|avif|svg|mp4|webm|css)$/i.test(text) &&
  !isClassList(text) &&
  !/[a-z]-\[[\d.]/.test(text) &&
  !/^(rgba?|hsla?|linear-gradient|radial-gradient|var|url|color-mix|oklch)\(/.test(text) &&
  (/\s/.test(text.trim()) || /^\p{Lu}/u.test(text)) &&
  !/^(https?:|\/|#|@\/|[a-z-]+:\S*$)/.test(text) &&
  !/^[A-Z0-9_]+$/.test(text);

/** "a" + "b" and `x` as the one string they make; null when it holds a value. */
function literal(node) {
  if (ts.isStringLiteralLike(node)) return node.text;
  if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isSatisfiesExpression(node)) return literal(node.expression);
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    const [left, right] = [literal(node.left), literal(node.right)];
    return left === null || right === null ? null : left + right;
  }
  return null;
}

/** The file an import path names, or undefined. */
const fileAt = (path) => [path, `${path}.ts`, `${path}.tsx`, `${path}/index.ts`, `${path}/index.tsx`].find((p) => /\.tsx?$/.test(p) && existsSync(p));
/** The file `spec` imports into `file`; null for a package's. */
const imported = (file, spec) => (spec.startsWith("@/") ? aliased(FRONT, spec.slice(2), fileAt) : spec.startsWith(".") ? fileAt(resolve(dirname(file), spec)) : null);

/** A client component, or a file that asks for the browser's text: drawn by client components, whoever imports it. */
const isClientFile = (file) => {
  const source = readFileSync(file, "utf8");
  return /^(?:\s|\/\*(?:[^*]|\*(?!\/))*\*\/|\/\/[^\n]*\n)*["']use client["']/.test(source) || /\buseSiteText\(/.test(source);
};

/** The plain files those import, through others too: a `t(…)` in one runs in the browser (the price list's FAQ was
 * English in 19 languages). Its other strings are data, translated where they are asked for. */
let importedByClients;
/** Imported by a client component for its constants; a server page runs its `t(…)` and hands the words down. */
const SERVER_WORDS = /\/features\/mcp\/guideLabels\.ts$/;
function runsInBrowser(file) {
  if (!importedByClients) {
    importedByClients = new Set();
    const queue = Object.values(AREAS).flat().flatMap(filesOf).filter(isClientFile);
    while (queue.length) {
      const next = queue.pop();
      if (importedByClients.has(next)) continue;
      importedByClients.add(next);
      const tree = ts.createSourceFile(next, readFileSync(next, "utf8"), ts.ScriptTarget.Latest, false, ts.ScriptKind.TSX);
      for (const node of tree.statements) {
        if (!(ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) || !node.moduleSpecifier || node.isTypeOnly || node.importClause?.isTypeOnly) continue;
        const target = imported(next, node.moduleSpecifier.text);
        if (target) queue.push(target);
      }
    }
  }
  return importedByClients.has(file) && !SERVER_WORDS.test(file);
}

/** A file's lines: what `t(…)` and `rich(…)` ask for, and every copy string of its objects and constants.
 * `client`: only those a browser asks for, or only those of the other files. */
function linesOf(file, client) {
  const own = isClientFile(file);
  if (client === false && own) return [];
  if (client && !own && !runsInBrowser(file)) return [];
  const asked = Boolean(client) && !own; // a plain file's t(…) alone
  const source = readFileSync(file, "utf8");
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, file.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const out = [];
  const copy = (node) => {
    const text = literal(node);
    if (text === null) visit(node);
    else if (!asked && isProse(text)) out.push(text);
  };
  const visit = (node) => {
    if (ts.isImportDeclaration(node) || ts.isTypeNode(node) || ts.isExportDeclaration(node)) return;
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && ["t", "rich"].includes(node.expression.text) && node.arguments.length) {
      const text = literal(node.arguments[0]);
      if (text !== null) out.push(text);
      node.arguments.slice(text === null ? 0 : 1).forEach(visit);
    } else if (ts.isPropertyAssignment(node)) {
      const name = ts.isIdentifier(node.name) || ts.isStringLiteral(node.name) ? node.name.text : "";
      const nested = ts.isObjectLiteralExpression(node.initializer) || ts.isArrayLiteralExpression(node.initializer);
      if (!CODE_KEYS.has(name) || nested) copy(node.initializer);
    } else if (ts.isArrayLiteralExpression(node)) node.elements.forEach(copy);
    else if (ts.isVariableDeclaration(node) && node.initializer) copy(node.initializer);
    else if (ts.isConditionalExpression(node)) [node.whenTrue, node.whenFalse].forEach(copy);
    else if (!(ts.isJsxAttribute(node) && CODE_KEYS.has(node.name.getText()))) ts.forEachChild(node, visit);
  };
  visit(tree);
  return out;
}

const sitePath = (file, lang) => join(SITE, lang, `${file}.json`);
/** A new language starts with no files. */
const readOr = (path, none) => (existsSync(path) ? readJson(path) : none);
const siteLines = (lang, files) => Object.assign({}, ...files.map((f) => readOr(sitePath(f, lang), {})));
/** The site's files: the same in every language. */
const FILES = Object.keys(AREAS).length ? [...Object.keys(AREAS), "ui", "tools-ui"] : [];

/** The site lines still to translate. A client component's line must be in a client file, whoever else has it. */
function siteTodo(area, lang) {
  const [base, side] = area.split(":");
  if (!AREAS[base]) throw new Error(`no area "${base}": ${Object.keys(AREAS).join(", ")}`);
  const inBrowser = side === "client" || base === "chrome";
  const have = siteLines(lang, inBrowser ? ["chrome", "ui", "tools-ui"] : FILES);
  const others = side === "client" ? [] : LANGS.flatMap((other) => Object.keys(siteLines(other, [base])));
  const lines = [...AREAS[base].flatMap(filesOf).flatMap((f) => linesOf(f, base === "chrome" ? undefined : inBrowser)), ...others];
  return [...new Set(lines)].filter((text) => !(text in have) && !KEPT.has(text));
}

function todo(what, lang) {
  if (what !== "app") {
    siteTodo(what, lang).forEach((text, i) => console.log(`${i + 1}|${toLine(text)}`));
    return;
  }
  const en = Object.entries(readJson(join(LOCALES, "en.json")));
  const done = readOr(join(LOCALES, `${lang}.json`), {});
  const from = Number(option("from") ?? 1);
  en.slice(from - 1, Number(option("to") ?? en.length)).forEach(([key, text], i) => {
    if (!(key in done) && !ENGLISH_KEYS.test(key)) console.log(`${from + i}|${key}|${toLine(text)}`);
  });
}

/** One writer at a time per file: several sessions may put into one catalogue at once. */
function locked(path, write) {
  const lock = `${path}.lock`;
  for (let tries = 0; ; tries++) {
    try {
      writeFileSync(lock, String(process.pid), { flag: "wx" });
      break;
    } catch (error) {
      if (error.code !== "EEXIST" || tries > 300) throw error;
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 100);
    }
  }
  try {
    write();
  } finally {
    rmSync(lock, { force: true });
  }
}

const numbered = (path) =>
  new Map(
    readFileSync(path, "utf8")
      .split("\n")
      .filter((line) => line.includes("|"))
      .map((line) => [line.slice(0, line.indexOf("|")).trim(), line.slice(line.indexOf("|") + 1)]),
  );

function put(what, lang, file) {
  const app = what === "app";
  const [base, side] = what.split(":");
  const path = app ? join(LOCALES, `${lang}.json`) : sitePath(side === "client" ? clientFile(base) : base, lang);
  const asked = numbered(option("todo"));
  const enKeys = app ? Object.keys(readJson(join(LOCALES, "en.json"))) : [];
  let count = 0;
  mkdirSync(dirname(path), { recursive: true });
  locked(path, () => {
    const have = readOr(path, {});
    for (const [number, text] of numbered(file)) {
      const line = asked.get(number);
      const key = line && (app ? line.slice(0, line.indexOf("|")) : fromLine(line));
      if (!key || !text) {
        console.warn(`skipped ${number}: ${key ? "empty" : "no such number"}`);
        continue;
      }
      have[key] = fromLine(text);
      count++;
    }
    const order = app ? enKeys.filter((key) => key in have) : Object.keys(have);
    writeJson(path, Object.fromEntries(order.map((key) => [key, have[key]])));
  });
  console.log(`${count} lines → ${relative(FRONT, path)}`);
}

/** The placeholders and tags of an app message, the ones inside a plural's branches too; and each plural's forms. */
function names(elements, out = { values: new Set(), tags: new Set(), plurals: [] }) {
  for (const el of elements) {
    if (el.type === TYPE.literal || el.type === TYPE.pound) continue;
    (el.type === TYPE.tag ? out.tags : out.values).add(el.value);
    if (el.type === TYPE.tag) names(el.children, out);
    if (el.type === TYPE.plural && el.pluralType !== "ordinal") out.plurals.push(Object.keys(el.options));
    if (el.type === TYPE.plural || el.type === TYPE.select) for (const branch of Object.values(el.options)) names(branch.value, out);
  }
  return out;
}
/** The plural forms a language counts whole numbers by (Romance "many" is for millions, left to "other"). */
const pluralForms = (lang) => {
  const rules = new Intl.PluralRules(lang);
  return [...new Set(Array.from({ length: 200 }, (_, n) => rules.select(n)))].filter((form) => form !== "other" && form !== "zero");
};
const same = (a, b) => [...a].sort().join() === [...b].sort().join();
/** A site line's plurals, `{n, plural, one {# …} other {# …}}` (lib/i18n/siteText.ts); one stands for its `{n}`. */
const SITE_PLURAL = /\{(\w+), plural, ((?:\w+ \{[^{}]*\}\s*)+)\}/g;
const marks = (text) => [...text.replace(SITE_PLURAL, "{$1}").matchAll(/\{(\w+)\}|<\/?(\w+)\s*\/?>/g)].map((m) => m[0]);

function check() {
  const facts = FILES.length ? readFacts() : null;
  let problems = 0;
  const fail = (text) => {
    problems++;
    console.log(`✗ ${text}`);
  };
  const en = readJson(join(LOCALES, "en.json"));
  for (const key of Object.keys(en)) if (!KEY_NAME.test(key) && !OLD_KEYS.has(key)) fail(`en.json ${key}: a key is area.name_in_snake_case`);
  for (const lang of LANGS) {
    const forms = pluralForms(lang);
    const own = readOr(join(LOCALES, `${lang}.json`), {});
    const missing = Object.keys(en).filter((key) => !(key in own) && !ENGLISH_KEYS.test(key));
    if (missing.length) fail(`${lang}.json: ${missing.length} keys missing (${missing.slice(0, 4).join(", ")}…)`);
    for (const [key, text] of Object.entries(own)) {
      if (!(key in en)) {
        fail(`${lang}.json ${key}: not in en.json`);
        continue;
      }
      try {
        const [a, b] = [names(parse(en[key])), names(parse(text))];
        if (!same(a.values, b.values) || !same(a.tags, b.tags)) fail(`${lang}.json ${key}: other placeholders or tags than English`);
        // A plural with "other" alone says the words are the same for every number.
        const lacks = forms.filter((form) => b.plurals.filter((has) => has.some((name) => /^[a-z]/.test(name) && name !== "other")).some((has) => !has.includes(form) && !(form === "one" && has.includes("=1")) && !(form === "two" && has.includes("=2"))));
        if (lacks.length) fail(`${lang}.json ${key}: a plural without ${lacks.join(", ")}`);
      } catch (error) {
        fail(`${lang}.json ${key}: ${error.message}`);
      }
    }
    for (const file of FILES) {
      for (const [text, translation] of Object.entries(readOr(sitePath(file, lang), {}))) {
        if (!same(marks(text), marks(translation))) fail(`site/${lang}/${file}: placeholders or tags differ in "${text.slice(0, 70)}"`);
        for (const [, , list] of translation.matchAll(SITE_PLURAL)) {
          const lacks = [...forms, "other"].filter((form) => !new RegExp(`(^|\\s)${form} \\{`).test(list));
          if (lacks.length) fail(`site/${lang}/${file}: a plural without ${lacks.join(", ")} in "${text.slice(0, 70)}"`);
        }
      }
    }
    // A line the code builds from a price or the trial's length is in no file as it stands, so the two lists above
    // cannot see it go English when the number changes: its numbers must be today's.
    const written = new Set(Object.keys(AREAS).flatMap((area) => AREAS[area].flatMap(filesOf)).flatMap((f) => linesOf(f)));
    for (const file of FILES) {
      for (const text of Object.keys(readOr(sitePath(file, lang), {}))) {
        if (written.has(text)) continue;
        const old = [...text.matchAll(/\$(\d+\.\d\d)|(\d+)-day (?:free )?trial|[Ff]ree for (\d+) days/g)].filter(
          ([, price, trial, free]) => (price ? !facts.prices.has(price) : (trial ?? free) !== facts.trial),
        );
        if (old.length) fail(`site/${lang}/${file}: an old price or trial length ("${old[0][0]}") in "${text.slice(0, 70)}"`);
      }
    }
    for (const area of Object.keys(AREAS)) {
      for (const part of area === "chrome" ? [area] : [area, `${area}:client`]) {
        const left = siteTodo(part, lang);
        if (left.length) fail(`site ${part} ${lang}: ${left.length} lines missing ("${left[0].slice(0, 50)}"…)`);
      }
    }
  }
  for (const { path, lines } of publicFiles()) {
    if (!existsSync(path) || JSON.stringify(readJson(path)) !== JSON.stringify(lines)) fail(`${relative(FRONT, path)} is old: node scripts/i18n.mjs public`);
  }
  console.log(problems ? `${problems} problems` : "ok");
  process.exitCode = problems ? 1 : 0;
}

/**
 * The app's lines a public page can draw: every catalogue key written in a file its pages reach
 * through imports, loaded later ones too (`import()`: a dialog opened on the page). A key built
 * from a template (`chat.${x}`) takes its whole family. So a search visitor loads a third of
 * the catalogue; a key missed here shows its `defaultMessage`, or its id where the call has none.
 * `more`: other folders of `PAGES` to count in.
 */
function publicKeys(enKeys, more = []) {
  const routes = readFileSync(aliased(FRONT, "edition/publicRoots.ts", (path) => (existsSync(path) ? path : null)), "utf8");
  const roots = [...routes.matchAll(/(?:TRANSLATED|ENGLISH)_ROOTS(?:: readonly string\[\])? = \[([\s\S]*?)\]/g)].flatMap((m) => [...m[1].matchAll(/^\s*"([^"]+)"|[[ ]"([^"]+)"/gm)].map((r) => r[1] ?? r[2]));
  const queue = routeDirs(join(FRONT, PAGES), []).flatMap((dir) => ["layout.tsx", "page.tsx", "not-found.tsx", "error.tsx"].map((name) => join(dir, name))).filter((file) => existsSync(file));
  for (const root of [...roots, ...more]) {
    for (const dir of routeDirs(join(FRONT, PAGES), root.split("/"))) {
      queue.push(...readdirSync(dir, { recursive: true }).filter((f) => /(^|\/)(page|layout|loading|error|not-found)\.tsx$/.test(f)).map((f) => join(dir, f)));
    }
  }
  const seen = new Set();
  const texts = new Set();
  const families = new Set();
  while (queue.length) {
    const file = queue.pop();
    if (seen.has(file)) continue;
    seen.add(file);
    const follow = (spec) => {
      const target = imported(file, spec);
      if (target) queue.push(target);
    };
    const visit = (node) => {
      if ((ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) && node.moduleSpecifier) {
        if (!(node.importClause?.isTypeOnly || node.isTypeOnly)) follow(node.moduleSpecifier.text);
      } else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword && ts.isStringLiteral(node.arguments[0])) follow(node.arguments[0].text);
      else if (ts.isStringLiteralLike(node)) texts.add(node.text);
      else if (ts.isTemplateExpression(node) && /^\w+\.[\w.]*$/.test(node.head.text)) families.add(node.head.text);
      ts.forEachChild(node, visit);
    };
    visit(ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX));
  }
  return enKeys.filter((key) => texts.has(key) || [...families].some((family) => key.startsWith(family)));
}

/**
 * Pages outside `edition/publicRoots.ts` that stand without `<AppText>` (components/i18n/AppText.tsx): they are opened
 * by people with no account yet, and the public header prefetches sign-in. English alone needs their lines here;
 * another language's whole catalogue is loaded there.
 */
const LIGHT_PAGES = ["(auth)", "p", "r"];

/** What a browser loads of each language on a public page, as it should be now: `public/<lang>.json` (the app's lines; the English is in every page's bundle) and `public/site/<lang>.json` (the client areas in one file). */
function publicFiles() {
  const en = readJson(join(LOCALES, "en.json"));
  const keys = publicKeys(Object.keys(en));
  const english = { path: join(LOCALES, "public/en.json"), lines: Object.fromEntries(publicKeys(Object.keys(en), LIGHT_PAGES).map((key) => [key, en[key]])) };
  return [english, ...LANGS.flatMap((lang) => {
    const own = readOr(join(LOCALES, `${lang}.json`), {});
    return [
      { path: join(LOCALES, "public", `${lang}.json`), lines: Object.fromEntries(keys.filter((key) => key in own).map((key) => [key, own[key]])) },
      { path: join(LOCALES, "public/site", `${lang}.json`), lines: siteLines(lang, ["chrome", "ui", "tools-ui"]) },
    ];
  })];
}

/** Today's prices and trial length, as lib/credits.ts states them. */
function readFacts() {
  const source = readFileSync(aliased(FRONT, "lib/credits", (path) => (existsSync(`${path}.ts`) ? `${path}.ts` : null)), "utf8");
  return {
    prices: new Set([...source.matchAll(/_USD = (\d+\.\d\d);/g)].map((m) => m[1])),
    trial: source.match(/TRIAL_DAYS = (\d+);/)[1],
  };
}

const [command, what, lang, file] = process.argv.slice(2);
if (command === "todo") todo(what, lang);
else if (command === "put") put(what, lang, file);
else if (command === "public") for (const { path, lines } of publicFiles()) {
  mkdirSync(dirname(path), { recursive: true });
  writeJson(path, lines);
} else if (command === "check") check();
else {
  console.error("usage: node scripts/i18n.mjs todo|put|public|check (see the header)");
  process.exitCode = 2;
}
