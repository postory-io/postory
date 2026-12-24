import { createElement, Fragment, isValidElement, type ReactNode } from "react";

import { DEFAULT_LOCALE, localeDir, type Locale } from "./config";
import { localizeHref } from "./routes";

/**
 * The public site's text. Its English lives where it is written (a page, a
 * `content.ts`), and a language is a dictionary from that English to its translation:
 * `locales/site/<lang>/<area>.json`. An English line with no translation yet (just
 * edited) shows in English, never an id or an error.
 *
 * The app's own text is react-intl's (`locales/<lang>.json`), as before.
 */
export type SiteDictionary = Readonly<Record<string, string>>;

type Values = Readonly<Record<string, string | number>>;
type RichValues = Readonly<Record<string, ReactNode | ((chunks: ReactNode) => ReactNode)>>;

export interface SiteText {
  locale: Locale;
  /** `t("Schedule {count} posts", { count: 3 })`. */
  t(text: string, values?: Values): string;
  /** Text with markup: `rich("Read <a>the guide</a>", { a: (c) => <Link href="…">{c}</Link> })`. */
  rich(text: string, values: RichValues): ReactNode;
  /** A content object (or a plain string) with every line it holds in the page's language. */
  tx<T>(content: T): T;
  /** `tx` for a page's `<head>` and JSON-LD: no invisible direction marks in what search engines read. */
  headTx<T>(content: T): T;
  /** A site path in the page's language: `/pricing` is `/es/pricing`. Links made with SiteLink need none. */
  href(path: string): string;
}

/** A label set inside a sentence: lower case, except German, whose nouns keep their capital. */
export const midSentence = (label: string, locale: Locale): string => (locale === "de" ? label : label.toLocaleLowerCase(locale));

/** Fields that name things for the code; the rest of a content object is text. */
const CODE_KEYS = new Set([
  "id", "key", "slug", "kind", "href", "src", "slot", "ref", "signupRef", "canonical", "icon", "mark", "mode", "type",
  "platform", "network", "networks", "rowNetworks", "related", "brand", "className", "ratio", "placement", "code", "command", "tool",
  // schema.org's own words
  "@type", "@id", "applicationCategory", "applicationSubCategory", "operatingSystem", "priceCurrency", "availability",
]);

const fill = (text: string, values?: Values) =>
  values ? text.replace(/\{(\w+)\}/g, (whole, name: string) => (name in values ? String(values[name]) : whole)) : text;

/** `…`: the form of the language for that number; `#` is the number. */
const PLURAL = /\{(\w+), plural, ((?:\w+ \{[^{}]*\}\s*)+)\}/g;

/** A line with its plural forms chosen; the number itself stays `{n}` for the filling. A count comes as a number or already written ("1 000"). */
const counted = (text: string, values: RichValues | undefined, locale: Locale) =>
  text.replace(PLURAL, (whole, name: string, list: string) => {
    const value = values?.[name];
    if (typeof value !== "number" && typeof value !== "string") return whole;
    const forms = Object.fromEntries([...list.matchAll(/(\w+) \{([^{}]*)\}/g)].map(([, form, words]) => [form, words]));
    const count = typeof value === "number" ? value : Number(value.replace(/\D/g, ""));
    return (forms[new Intl.PluralRules(locale).select(count)] ?? forms.other).replaceAll("#", `{${name}}`);
  });

/** A price, a size or a ratio: in a right-to-left sentence its parts would swap sides ("19.99$", "1350 × 1080"). */
const MEASURE = /\$\d[\d.,]*(?:[–-]\$?\d[\d.,]*)?|\d[\d.,]*(?:\s?[×÷]\s?\d[\d.,]*)+(?:\s?px)?/g;
/** Such a piece set apart left to right (the marks are invisible). */
const apart = (text: string) => text.replace(MEASURE, "\u2066$&\u2069");
const together = (text: string) => text.replace(/[\u2066\u2069]/g, "");
const asItIs = (text: string) => text;

const TOKEN = /<(\w+)>([\s\S]*?)<\/\1>|<(\w+)\s*\/>|\{(\w+)\}/g;

function richNodes(text: string, values: RichValues, plain: (text: string) => string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(TOKEN)) {
    if (match.index > last) nodes.push(plain(text.slice(last, match.index)));
    last = match.index + match[0].length;
    const [whole, tag, inner, empty, name] = match;
    const value = values[tag ?? empty ?? name];
    if (value === undefined) nodes.push(whole);
    else if (typeof value === "string") nodes.push(plain(value));
    else if (typeof value === "function") nodes.push(value(tag ? keyed(richNodes(inner, values, plain)) : null));
    else nodes.push(value);
  }
  if (last < text.length) nodes.push(plain(text.slice(last)));
  return nodes;
}

/** One node as itself, several as spread children, so React asks for no keys. */
const keyed = (nodes: ReactNode[]): ReactNode => (nodes.length === 1 ? nodes[0] : createElement(Fragment, null, ...nodes));

function translated(value: unknown, dictionary: SiteDictionary, plain: (text: string) => string): unknown {
  if (typeof value === "string") return plain(dictionary[value] ?? value);
  if (Array.isArray(value)) return value.map((item) => translated(item, dictionary, plain));
  if (!value || typeof value !== "object" || isValidElement(value)) return value;
  const proto: unknown = Object.getPrototypeOf(value);
  if (proto !== Object.prototype && proto !== null) return value;
  // A component held by reference (forwardRef, memo, lazy) is an object too.
  if ("$$typeof" in value) return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [key, CODE_KEYS.has(key) && typeof item === "string" ? item : translated(item, dictionary, plain)]),
  );
}

export function makeSiteText(locale: Locale, dictionary: SiteDictionary): SiteText {
  const english = locale === DEFAULT_LOCALE;
  const of = (text: string) => dictionary[text] ?? text;
  const plain = localeDir(locale) === "rtl" ? apart : asItIs;
  return {
    locale,
    t: (text, values) => plain(fill(counted(of(text), values, locale), values)),
    rich: (text, values) => keyed(richNodes(counted(of(text), values, locale), values, plain)),
    tx: (content) => (english ? content : (translated(content, dictionary, plain) as typeof content)),
    headTx: (content) => (english ? content : (translated(content, dictionary, together) as typeof content)),
    href: (path) => localizeHref(path, locale),
  };
}
