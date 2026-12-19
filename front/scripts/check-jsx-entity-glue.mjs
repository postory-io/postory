#!/usr/bin/env node
/**
 * BLOCKING prod-build check: no JSX text loses its leading space to the
 * compiler's entity bug.
 *
 * Next 16 (SWC/Turbopack) drops the leading space of a JSX text node that
 * follows an element or `{expression}` when that text (a) spans several source
 * lines AND (b) contains an HTML entity (`&apos;`, `&amp;`, `&mdash;` ...).
 * `<strong>2-7 days</strong> once you stop\n what&apos;s...` renders
 * `</strong>once`. The source is right;
 * the output is not, so nothing but a scan of the source can see it.
 *
 * Fix a hit with an explicit `{" "}` before the text, or put the text on one line.
 *
 * USAGE (from `front/`): node scripts/check-jsx-entity-glue.mjs [--fix]
 * --fix rewrites every hit in place with {" "}.
 * Exit 0 = none, 1 = at least one hit (listed as file:line).
 */
import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import ts from "typescript";

const ROOTS = ["src", "cloud"].map((tree) => resolve(process.cwd(), tree)).filter((dir) => existsSync(dir));
const hits = [];
const FIX = process.argv.includes("--fix");

function walk(dir) {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, e.name);
    if (e.isDirectory()) walk(p);
    else if (p.endsWith(".tsx")) scan(p);
  }
}

function scan(file) {
  const text = readFileSync(file, "utf8");
  if (!text.includes("&")) return;
  const sf = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const edits = [];
  const visit = (node) => {
    if (ts.isJsxElement(node) || ts.isJsxFragment(node)) {
      const kids = node.children;
      kids.forEach((k, i) => {
        if (i === 0 || !ts.isJsxText(k)) return;
        const raw = text.slice(k.pos, k.end);
        if (/^[ \t]+\S/.test(raw) && /\n/.test(raw) && /&[#a-zA-Z0-9]+;/.test(raw)) {
          const { line } = sf.getLineAndCharacterOfPosition(k.pos + raw.search(/\S/));
          edits.push(k.pos);
          hits.push(`${relative(process.cwd(), file)}:${line + 1}`);
        }
      });
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  if (FIX && edits.length) {
    let out = text;
    // Back to front so earlier offsets stay valid: the leading blanks become {" "}.
    for (const pos of edits.sort((a, b) => b - a)) {
      const blanks = /^[ \t]+/.exec(out.slice(pos))[0].length;
      out = out.slice(0, pos) + '{" "}' + out.slice(pos + blanks);
    }
    writeFileSync(file, out);
  }
}

ROOTS.forEach(walk);
if (hits.length && !FIX) {
  console.error("JSX text loses its leading space (multi-line + HTML entity). Add {\" \"} before it or keep it on one line:");
  for (const h of hits) console.error("  " + h);
  process.exit(1);
}
console.log("check-jsx-entity-glue: ok");
