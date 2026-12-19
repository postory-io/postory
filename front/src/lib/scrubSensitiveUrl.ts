/**
 * Redact credentials out of a URL before it is reported anywhere.
 *
 * Password-reset and email-verification links used to carry their token in the
 * query string, which put a live account-takeover credential into three places
 * at once: nginx access logs on the origin, Cloudflare's edge logs, and
 * Product analytics' `$current_url` on every pageview of the page it landed on. The
 * emails now put the token in the fragment and the pages scrub it on arrival —
 * but this is the backstop, because it covers links already sitting in inboxes,
 * any page that forgets to scrub, and `$referrer` when the user clicks onward.
 *
 * Redacts rather than drops the key, so a funnel that counts "arrived with a
 * token" still works.
 */

import { EDITION_SENSITIVE_KEYS, EDITION_SENSITIVE_PATH_RES } from "@/lib/sensitiveUrlRoutes";

/**
 * Query/fragment keys whose value is a credential.
 *
 * `code` and `state` are here for the OAuth callbacks: an authorization code is
 * single-use but not yet used at the moment the pageview fires.
 */
const SENSITIVE_KEYS = new Set([
  "token",
  "access_token",
  "id_token",
  "refresh_token",
  "reset_token",
  "verification_token",
  "code",
  "state",
  "password",
  "secret",
  "api_key",
  "apikey",
  "auth",
  "session",
  "session_id",
  "ticket",
  // /app's `#postory-capture=`: a page or selection shared from Chrome.
  "postory-capture",
  // /ai-apps/connect's `?txn=`: an AI app's pending OAuth consent.
  "txn",
  ...EDITION_SENSITIVE_KEYS,
]);

/** A t.me deep link hands its value to the bot: our one-time connect token. */
const TELEGRAM_LINK_KEYS = new Set(["start", "startgroup"]);

const REDACTED = "REDACTED";

/** The host a relative value resolves against: our own page. */
const RELATIVE_BASE = "http://scrub.invalid";

const OUR_HOST = /^(?:(?:.+\.)?postory\.io|localhost|scrub\.invalid)$/;

/**
 * A client review link, a post preview link and a public chat (`/share/`): the token is the
 * capability. On our hosts only: reddit.com/r/<sub> and
 * instagram.com/p/<id> are public pages, and a subreddit is a marketing read.
 */
const OUR_HOST_PATH_RES = [/^(\/r\/)[^/]+/, /^(\/p\/)[^/]+/, /^(\/share\/)[^/]+/];

/**
 * Path patterns whose LAST segment is a credential: a link that has to be
 * emailable or shareable carries its token in the path, so the path itself needs
 * redaction before it is reported.
 */
export const SENSITIVE_PATH_RES = [
  ...EDITION_SENSITIVE_PATH_RES,
  ...OUR_HOST_PATH_RES,
  // The public API those pages call.
  /^(\/api\/public\/(?:review|share|chat)\/)[^/]+/,
  // Session replay records every request URL: the remaining routes with a token.
  /^(\/api\/auth\/verify-email\/)[^/]+/,
  /^(\/api\/accounts\/telegram\/connect\/)[^/]+/,
  /^(\/api\/mcp\/oauth\/txn\/)[^/]+/,
];

function scrubPath(pathname: string, host: string): { value: string; changed: boolean } {
  for (const re of SENSITIVE_PATH_RES) {
    if (OUR_HOST_PATH_RES.includes(re) && !OUR_HOST.test(host)) continue;
    if (re.test(pathname)) {
      return { value: pathname.replace(re, `$1${REDACTED}`), changed: true };
    }
  }
  return { value: pathname, changed: false };
}

/**
 * Only the redacted values change: a re-serialized query would encode the rest
 * (`@` to `%40`) and hide a YouTube name from the mask that runs after this one.
 */
function scrubParams(search: string, host: string): { value: string; changed: boolean } {
  const value = search.replace(/([^?&=]+)=([^&]*)/g, (pair, key: string, raw: string) => {
    const [[name, decoded]] = new URLSearchParams(pair);
    if (!decoded) return pair;
    if (SENSITIVE_KEYS.has(name.toLowerCase()) || (host === "t.me" && TELEGRAM_LINK_KEYS.has(name))) {
      return `${key}=${REDACTED}`;
    }
    // A post-auth destination (`?next=/reset-password?token=…`) carries the inner
    // page's credentials in its own query: scrub that URL too.
    if (!/^(?:\/(?!\/)|https?:\/\/)/i.test(decoded)) return pair;
    const inner = scrubSensitiveUrl(decoded);
    if (inner === decoded) return pair;
    return `${key}=${raw === decoded ? inner : encodeURIComponent(inner)}`;
  });
  return { value, changed: value !== search };
}

/**
 * Returns `url` with every sensitive query and fragment value replaced.
 *
 * Non-URL input is returned untouched — this runs on arbitrary event properties
 * and must never throw into the analytics pipeline.
 */
export function scrubSensitiveUrl(url: string): string {
  if (typeof url !== "string" || !url) return url;

  try {
    // A base is required for relative values like "/reset-password?token=x",
    // which is what `$pathname` looks like. The base is stripped again below.
    const isAbsolute = /^[a-z][a-z0-9+.-]*:/i.test(url);
    const parsed = new URL(url, isAbsolute ? undefined : RELATIVE_BASE);

    const query = scrubParams(parsed.search, parsed.hostname);
    if (query.changed) parsed.search = query.value;

    const path = scrubPath(parsed.pathname, parsed.hostname);
    if (path.changed) parsed.pathname = path.value;

    let hashChanged = false;
    // The fragment is where the tokens live now. It never reaches a server log,
    // but product analytics reads `location.href` client-side, so it very much reaches
    // Analytics.
    if (parsed.hash.length > 1) {
      const hash = scrubParams(parsed.hash.slice(1), parsed.hostname);
      if (hash.changed) {
        parsed.hash = `#${hash.value}`;
        hashChanged = true;
      }
    }

    // Nothing was redacted — hand back the original string rather than a
    // re-serialized one. `new URL(value, base)` normalizes, and a value that is
    // not a URL at all resolves against the base as a PATH: product analytics' `$direct`
    // referrer sentinel came back as "/$direct".
    if (!query.changed && !hashChanged && !path.changed) return url;

    const out = parsed.toString();
    return isAbsolute ? out : out.replace(RELATIVE_BASE, "");
  } catch {
    return url;
  }
}

/**
 * Event properties that hold a URL and therefore need scrubbing.
 *
 * `$host` is deliberately absent: a hostname has no query and no fragment, so it
 * can never carry a credential — listing it was pure downside.
 */
export const URL_PROPERTIES = [
  "$current_url",
  "$initial_current_url",
  "$referrer",
  "$initial_referrer",
  "$pathname",
  "$initial_pathname",
  "$session_entry_url",
  "$session_entry_pathname",
  "$session_entry_referrer",
  // The page before this one, on the next $pageview / $pageleave: a token route
  // left behind (/r/<token>) rides on the page after it.
  "$prev_pageview_pathname",
  "$external_click_url",
] as const;

type Properties = Record<string, unknown>;

/**
 * Scrub a whole product analytics event in place, as `before_send` gets it.
 *
 * Two passes. By name (scrubEventUrls), for values only a known property says
 * are URLs: relative paths, heatmap keys, element attributes. Then every other
 * string at any depth, for the URLs inside it: the SDK nests hrefs in person
 * properties, web vitals, stack frames and console messages, and a list of
 * names missed one in each review of. Text without a credential
 * comes back as it was.
 */
export function scrubEvent(
  event: { properties?: Properties; $set?: Properties; $set_once?: Properties } | null | undefined,
): void {
  if (!event) return;
  const properties = event.properties;
  for (const bag of [properties, event.$set, event.$set_once, properties?.$set, properties?.$set_once]) {
    scrubEventUrls(bag as Properties | undefined);
  }
  scrubNested(event, 0);
  // Replay is scrubbed at its source (scrubReplayRequest, scrubReplayAttribute);
  // the console recorder has no such hook.
  const snapshots = properties?.$snapshot_data;
  if (Array.isArray(snapshots)) {
    for (const entry of snapshots) {
      if (entry?.data?.plugin === "rrweb/console@1") scrubNested(entry.data, 0);
    }
  }
}

/** Large, and scrubbed elsewhere: recorded DOM, heatmap points. */
const SKIPPED_KEYS = new Set(["$snapshot_data", "$heatmap_data"]);

function scrubNested(target: unknown, depth: number): void {
  if (!target || typeof target !== "object" || depth > 12) return;
  const record = target as Properties;
  for (const [key, value] of Object.entries(record)) {
    if (typeof value === "string") {
      const scrubbed = scrubText(value);
      if (scrubbed !== value) record[key] = scrubbed;
    } else if (!SKIPPED_KEYS.has(key)) {
      scrubNested(value, depth + 1);
    }
  }
}

const URL_IN_TEXT = /https?:\/\/[^\s"'`<>\\]+/gi;

/** A stack line's `:12:34`, and the bracket or punctuation after a URL. */
const AFTER_URL = /(?::\d+){0,2}[)\],.;:]*$/;

/** SENSITIVE_PATH_RES not preceded by a host or a longer path. */
const TOKEN_PATH_IN_TEXT = new RegExp(
  `(^|[^\\w.~%/-])(${SENSITIVE_PATH_RES.map((re) => re.source.slice(1).replace(/\[\^\\?\/\]\+$/, "")).join("|")})[^\\s/?#"'\`<>\\\\),;:]+`,
  "g",
);

/** Text with the credentials of the URLs inside it redacted; other text comes back as it was. */
export function scrubText(text: string): string {
  if (!text.includes("/")) return text;
  if (/^https?:\/\/\S+$/i.test(text)) return scrubSensitiveUrl(text);
  return text
    .replace(URL_IN_TEXT, (url) => {
      const end = url.search(AFTER_URL);
      return scrubSensitiveUrl(url.slice(0, end)) + url.slice(end);
    })
    .replace(TOKEN_PATH_IN_TEXT, (_match, before: string, path: string) => `${before}${path}${REDACTED}`);
}

const INITIAL_PERSON_INFO = "$initial_person_info";

/**
 * the analytics library keeps the browser's first href and referrer for `$initial_*`: in
 * its cookie, which goes out with every request, and in the body of /flags,
 * which `before_send` never sees. Scrub the stored copy; it is written at the
 * start of a capture, so `before_send` is the first chance.
 */
export function scrubStoredPersonInfo(
  persistence: { props: Properties; register(props: Properties): unknown } | null | undefined,
): void {
  const info = persistence?.props?.[INITIAL_PERSON_INFO];
  if (!persistence || !info || typeof info !== "object") return;
  const { u, r } = info as { u?: unknown; r?: unknown };
  const clean = {
    ...info,
    ...(typeof u === "string" ? { u: scrubSensitiveUrl(u) } : {}),
    ...(typeof r === "string" ? { r: scrubSensitiveUrl(r) } : {}),
  } as Properties;
  if (clean.u !== u || clean.r !== r) persistence.register({ [INITIAL_PERSON_INFO]: clean });
}

/** Scrub the properties whose name says they hold a URL, in place. */
export function scrubEventUrls(properties: Properties | undefined): void {
  if (!properties || typeof properties !== "object") return;
  for (const key of URL_PROPERTIES) {
    const value = properties[key];
    if (typeof value === "string") {
      properties[key] = scrubSensitiveUrl(value);
    }
  }
  const heatmap = properties.$heatmap_data;
  if (heatmap && typeof heatmap === "object") {
    properties.$heatmap_data = scrubHeatmapKeys(heatmap as Record<string, unknown>);
  }
  if (typeof properties.$elements_chain === "string") {
    properties.$elements_chain = scrubElementsChain(properties.$elements_chain);
  }
  // The same elements unserialized: `$dead_click` always sends them too.
  if (Array.isArray(properties.$elements)) {
    for (const element of properties.$elements) {
      scrubStrings(element, (key, value) => scrubReplayAttribute(key.replace(/^attr__/, ""), value));
    }
  }
}

function scrubStrings(target: unknown, scrub: (key: string, value: string) => string): void {
  if (!target || typeof target !== "object") return;
  const record = target as Record<string, unknown>;
  for (const [key, value] of Object.entries(record)) {
    if (typeof value === "string") record[key] = scrub(key, value);
  }
}

/**
 * One `key="value"` of product analytics' `$elements_chain`, quotes inside escaped as
 * `\"`. Every pair is matched, not only URLs, so text that reads like an
 * attribute stays inside its own value. A chain cut at product analytics' length limit
 * ends without its closing quote.
 */
const CHAIN_ATTRIBUTE = /([\w:-]*)="((?:\\"|[^"])*)("|$)/g;

function scrubElementsChain(chain: string): string {
  if (!MAY_CARRY_CREDENTIAL.test(chain)) return chain;
  return chain.replace(CHAIN_ATTRIBUTE, (match, key: string, value: string, close: string) => {
    // The tag's classes and a ":" precede the first key (`a.md:flex:attr__href=`).
    const name = key.slice(key.lastIndexOf(":") + 1).replace(/^attr__/, "");
    const raw = value.replace(/\\"/g, '"');
    const scrubbed = scrubReplayAttribute(name, raw);
    return scrubbed === raw ? match : `${key}="${scrubbed.replace(/"/g, '\\"')}${close}`;
  });
}

/** `$heatmap_data` is `{ <page href>: points[] }`; two hrefs may redact to one. */
function scrubHeatmapKeys(data: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [href, points] of Object.entries(data)) {
    const key = scrubSensitiveUrl(href);
    const seen = out[key];
    out[key] = Array.isArray(seen) && Array.isArray(points) ? [...seen, ...points] : points;
  }
  return out;
}

/** What the analytics library hands the mask: a network request, or `{ name: <page href> }`. */
type ReplayRequest = {
  name?: string;
  url?: string;
  requestBody?: string | null;
  responseBody?: string | null;
};

/**
 * `session_recording.maskCapturedNetworkRequestFn`: session replay takes its
 * page hrefs (rrweb Meta, `$pageview`, `$url_changed`) and request URLs through
 * this function only, never through `before_send`.
 *
 * Always returns the request: a nullish result makes the recorder drop it. A
 * custom mask also replaces product analytics' own payload scrubbing, so a body — none
 * is recorded today — is redacted whole rather than let through unscrubbed.
 */
export function scrubReplayRequest<T extends ReplayRequest>(request: T): T {
  const out = { ...request };
  if (typeof out.name === "string") out.name = scrubSensitiveUrl(out.name);
  if (typeof out.url === "string") out.url = scrubSensitiveUrl(out.url);
  if (out.requestBody) out.requestBody = REDACTED;
  if (out.responseBody) out.responseBody = REDACTED;
  return out;
}

/**
 * Attributes whose value is a URL. rrweb makes href, src, xlink:href, background
 * and data absolute against the page, so a bare `#anchor` carries the page's own
 * token; an iframe's src is recorded as rr_src. The rest are recorded verbatim.
 */
const URL_ATTRIBUTES = new Set([
  "href",
  "src",
  "rr_src",
  "action",
  "formaction",
  "xlink:href",
  "background",
  "data",
  "poster",
  "content",
]);

/** A credential sits in a query, a fragment or one of SENSITIVE_PATH_RES. */
const MAY_CARRY_CREDENTIAL = new RegExp(
  ["[?#]", ...SENSITIVE_PATH_RES.map((re) => re.source.slice(1))].join("|"),
);

const CSS_URL = /url\((["']?)([^"')]+)\1\)/g;

/**
 * `session_recording.maskAttributeFn`: the DOM half of session replay, called
 * for every attribute of a snapshot or mutation — so it returns the same string
 * at once for all but a URL that may carry a credential. The elements of an
 * `$autocapture` event go through it too (scrubEventUrls).
 */
export function scrubReplayAttribute(name: string, value: string): string {
  if (name === "style") {
    // rrweb resolves a relative `url(#id)` against the page's full href.
    if (!value.includes("url(") || !MAY_CARRY_CREDENTIAL.test(value)) return value;
    return value.replace(CSS_URL, (match, quote: string, url: string) => {
      const scrubbed = scrubAttributeUrl(url);
      return scrubbed === url ? match : `url(${quote}${scrubbed}${quote})`;
    });
  }
  return URL_ATTRIBUTES.has(name) ? scrubAttributeUrl(value) : value;
}

function scrubAttributeUrl(value: string): string {
  // Inlined images run to megabytes and hold no URL.
  if (value.startsWith("data:") || !MAY_CARRY_CREDENTIAL.test(value)) return value;
  return scrubSensitiveUrl(value);
}
