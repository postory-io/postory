/**
 * `scrubSensitiveUrl` runs inside product analytics' `before_send`, so it sees 100% of
 * production client events. It has two jobs that pull against each other:
 * redact credentials out of the URL properties, and leave everything else byte
 * for byte alone. It used to fail the second one — `new URL(value, base)`
 * re-serialized every value it was handed, so a value that is not a URL at all
 * resolved against the base as a PATH and came back with a leading slash
 * ("postory.io" -> "/postory.io", product analytics' direct-traffic sentinel "$direct"
 * -> "/$direct"), which silently broke every Host and Referrer breakdown.
 */
import { describe, expect, it, vi } from "vitest";

import {
  SENSITIVE_PATH_RES,
  URL_PROPERTIES,
  scrubEvent,
  scrubEventUrls,
  scrubReplayAttribute,
  scrubReplayRequest,
  scrubSensitiveUrl,
  scrubStoredPersonInfo,
} from "./scrubSensitiveUrl";

describe("scrubSensitiveUrl", () => {
  it.each([
    ["a bare production host", "postory.io"],
    ["a www host", "www.postory.io"],
    ["a host with a port", "postory.io:8443"],
    ["the analytics direct-traffic sentinel", "$direct"],
    ["an absolute URL with no path", "https://postory.io"],
    ["a relative path", "/reset-password"],
    ["a URL whose params are all benign", "https://postory.io/blog?utm_source=x"],
    ["a value that is not a URL at all", "not a url"],
  ])("returns %s untouched", (_label, value) => {
    expect(scrubSensitiveUrl(value)).toBe(value);
  });

  it("redacts a token in the query and keeps the other params", () => {
    expect(
      scrubSensitiveUrl("https://postory.io/verify?token=abc&next=/dash"),
    ).toBe("https://postory.io/verify?token=REDACTED&next=/dash");
  });

  it("redacts a token in the fragment", () => {
    expect(scrubSensitiveUrl("/reset-password#token=abc")).toBe(
      "/reset-password#token=REDACTED",
    );
  });

  it("redacts a percent-encoded key", () => {
    expect(scrubSensitiveUrl("/verify?%74oken=abc")).toBe(
      "/verify?%74oken=REDACTED",
    );
  });

  it("redacts an uppercase key", () => {
    expect(scrubSensitiveUrl("/verify?TOKEN=abc")).toBe(
      "/verify?TOKEN=REDACTED",
    );
  });

  it("redacts the OAuth callback code and state", () => {
    expect(scrubSensitiveUrl("https://postory.io/x?code=a&state=b")).toBe(
      "https://postory.io/x?code=REDACTED&state=REDACTED",
    );
  });

  it("keeps a relative value relative after a redaction", () => {
    const out = scrubSensitiveUrl("/reset-password?token=abc");
    expect(out).toBe("/reset-password?token=REDACTED");
    expect(out).not.toContain("scrub.invalid");
  });

  // Capability tokens in a path: the pages and the API endpoints they call (the
  // fetch-failure reporters send the endpoint on a network/gateway error).
  it.each([
    ["/share/tok_secret", "/share/REDACTED"],
    ["/api/public/review/tok_secret/comments", "/api/public/review/REDACTED/comments"],
    ["/api/auth/verify-email/tok_secret", "/api/auth/verify-email/REDACTED"],
    ["/api/accounts/telegram/connect/tok_secret", "/api/accounts/telegram/connect/REDACTED"],
    ["/api/mcp/oauth/txn/tok_secret", "/api/mcp/oauth/txn/REDACTED"],
    [
      "http://localhost:5551/api/public/share/tok_secret/image.png",
      "http://localhost:5551/api/public/share/REDACTED/image.png",
    ],
  ])("redacts the token path segment in %s", (input, expected) => {
    expect(scrubSensitiveUrl(input)).toBe(expected);
  });

  it("redacts a session id next to a path token", () => {
    expect(scrubSensitiveUrl("/share/tok_secret?view=1&session_id=cs_test_abc")).toBe(
      "/share/REDACTED?view=1&session_id=REDACTED",
    );
  });

  it("redacts a token inside a sign-up next", () => {
    const out = scrubSensitiveUrl("/register?ref=x&next=%2Freset-password%3Ftoken%3Dtok_secret");
    expect(out).not.toContain("tok_secret");
    expect(new URL(out, "https://x.invalid").searchParams.get("next")).toBe("/reset-password?token=REDACTED");
    // A plain next with nothing secret is left as it was.
    expect(scrubSensitiveUrl("/register?next=%2Fcalendar")).toBe("/register?next=%2Fcalendar");
  });

  it("redacts a capture shared from Chrome out of /app's fragment", () => {
    expect(scrubSensitiveUrl("https://postory.io/app#postory-capture=eyJ2IjoxfQ")).toBe(
      "https://postory.io/app#postory-capture=REDACTED",
    );
  });

  it.each([
    ["https://postory.io/r/AbC_d-1", "https://postory.io/r/REDACTED"],
    ["/p/AbC_d-1", "/p/REDACTED"],
    ["/api/public/review/AbC_d-1/comments", "/api/public/review/REDACTED/comments"],
    ["/api/public/share/AbC_d-1", "/api/public/share/REDACTED"],
    ["/share/AbC_d-1", "/share/REDACTED"],
    ["/api/public/chat/AbC_d-1", "/api/public/chat/REDACTED"],
  ])("redacts the token of a review or preview link: %s", (url, expected) => {
    expect(scrubSensitiveUrl(url)).toBe(expected);
  });

  it.each([
    "https://www.reddit.com/r/socialmedia/",
    "https://reddit.com/r/socialmedia/comments/1abc/title/?utm_source=share",
    "https://www.instagram.com/p/DAbCdEf/",
    "https://notpostory.io/r/AbC_d-1",
    "https://postory.io.example.com/p/AbC_d-1",
  ])("keeps another site's /r/ or /p/ path: %s", (url) => {
    const event = { properties: { $referrer: url, text: `from ${url}, then`, nested: { href: url } } };
    const before = structuredClone(event);
    scrubEvent(event);
    expect(event).toEqual(before);
    expect(scrubReplayAttribute("href", url)).toBe(url);
    expect(scrubReplayRequest({ name: url })).toEqual({ name: url });
  });

  it.each([
    "https://postory.io",
    "https://www.postory.io",
    "https://api.postory.io:8443",
    "http://localhost:5550",
    "",
  ])("redacts our own /r/ and /p/ path on %j, also inside text", (origin) => {
    for (const prefix of ["/r/", "/p/", "/share/"]) {
      const event = (token: string) => ({
        properties: { $referrer: `${origin}${prefix}${token}`, text: `from ${origin}${prefix}${token}, then` },
      });
      const raw = event("AbC_d-1");
      scrubEvent(raw);
      expect(raw).toEqual(event("REDACTED"));
    }
  });

  it("still scrubs another site's query, and the path rules that name our own routes", () => {
    expect(scrubSensitiveUrl("https://www.reddit.com/r/socialmedia/?token=tok_secret&sort=new")).toBe(
      "https://www.reddit.com/r/socialmedia/?token=REDACTED&sort=new",
    );
    expect(
      scrubSensitiveUrl(`https://www.reddit.com/r/socialmedia/?u=${encodeURIComponent("https://postory.io/r/AbC_d-1")}`),
    ).toBe(`https://www.reddit.com/r/socialmedia/?u=${encodeURIComponent("https://postory.io/r/REDACTED")}`);
    expect(scrubSensitiveUrl("https://example.com/api/public/share/AbC_d-1")).toBe(
      "https://example.com/api/public/share/REDACTED",
    );
  });

  it("leaves a path that only starts like a token route alone", () => {
    expect(scrubSensitiveUrl("/resources/guide")).toBe("/resources/guide");
    expect(scrubSensitiveUrl("/pricing")).toBe("/pricing");
  });

  it("redacts only a t.me link's connect token, wherever `start` means something else it stays", () => {
    expect(scrubSensitiveUrl("https://t.me/postory_bot?start=tok_secret")).toBe("https://t.me/postory_bot?start=REDACTED");
    expect(scrubSensitiveUrl("https://t.me/postory_bot?startgroup=tok_secret&admin=a+b")).toBe(
      "https://t.me/postory_bot?startgroup=REDACTED&admin=a+b",
    );
    expect(scrubSensitiveUrl("https://t.me/postory_bot?startchannel&admin=a+b")).toBe(
      "https://t.me/postory_bot?startchannel&admin=a+b",
    );
    expect(scrubSensitiveUrl("/analytics?start=2026-11-01")).toBe("/analytics?start=2026-11-01");
  });

  it("redacts an AI app's pending consent", () => {
    expect(scrubSensitiveUrl("/ai-apps/connect?txn=tok_secret")).toBe("/ai-apps/connect?txn=REDACTED");
  });

  it("redacts every repeat of a key, a whole URL in a value and a query inside the fragment", () => {
    expect(scrubSensitiveUrl("/a?code=s1_secret&code=s2_secret")).toBe("/a?code=REDACTED&code=REDACTED");
    expect(scrubSensitiveUrl(`/_next/image?url=${encodeURIComponent("https://a.io/b.png?token=tok_secret")}&w=64`)).toBe(
      `/_next/image?url=${encodeURIComponent("https://a.io/b.png?token=REDACTED")}&w=64`,
    );
    expect(scrubSensitiveUrl("/a#/b?token=tok_secret")).toBe("/a#/b?token=REDACTED");
  });

  it.each([["", ""], [undefined, undefined], [null, null], [42, 42]])(
    "returns non-string input %s untouched",
    (value, expected) => {
      expect(() =>
        scrubSensitiveUrl(value as unknown as string),
      ).not.toThrow();
      expect(scrubSensitiveUrl(value as unknown as string)).toBe(expected);
    },
  );
});

describe("URL_PROPERTIES", () => {
  // $host holds a hostname: no query, no fragment, nothing to redact. Scrubbing
  // it only ever rewrote it.
  it("does not include $host", () => {
    expect(URL_PROPERTIES).not.toContain("$host");
  });
});

describe("scrubEventUrls", () => {
  it("redacts only the property that carries a credential", () => {
    const properties: Record<string, unknown> = {
      $host: "postory.io",
      $referrer: "$direct",
      $initial_referrer: "$direct",
      $pathname: "/verify",
      $current_url: "https://postory.io/verify?token=a",
      $screen_height: 900,
    };

    scrubEventUrls(properties);

    expect(properties).toEqual({
      $host: "postory.io",
      $referrer: "$direct",
      $initial_referrer: "$direct",
      $pathname: "/verify",
      $current_url: "https://postory.io/verify?token=REDACTED",
      $screen_height: 900,
    });
  });

  it.each(["$session_entry_pathname", "$session_entry_referrer", "$prev_pageview_pathname"])(
    "redacts %s, which product analytics sets on every later event of the visit",
    (key) => {
      const properties = { [key]: "/share/tok_secret" };
      scrubEventUrls(properties);
      expect(properties[key]).toBe("/share/REDACTED");
    },
  );

  it("redacts a review link's token left in the next page's previous pathname", () => {
    const properties: Record<string, unknown> = { $pathname: "/calendar", $prev_pageview_pathname: "/r/AbC_d-1" };
    scrubEventUrls(properties);
    expect(properties).toEqual({ $pathname: "/calendar", $prev_pageview_pathname: "/r/REDACTED" });
  });

  it("redacts heatmap page keys and merges the points of keys that become one", () => {
    const properties: Record<string, unknown> = {
      $heatmap_data: {
        "https://postory.io/auth/x/callback?code=a": [{ x: 1 }],
        "https://postory.io/auth/x/callback?code=b": [{ x: 2 }, { x: 3 }],
        "https://postory.io/dashboard?tab=x": [{ x: 4 }],
      },
    };

    scrubEventUrls(properties);

    expect(properties.$heatmap_data).toEqual({
      "https://postory.io/auth/x/callback?code=REDACTED": [{ x: 1 }, { x: 2 }, { x: 3 }],
      "https://postory.io/dashboard?tab=x": [{ x: 4 }],
    });
  });

  it.each([null, undefined, "x"])("leaves a heatmap payload of %s alone", (value) => {
    const properties: Record<string, unknown> = { $heatmap_data: value };
    scrubEventUrls(properties);
    expect(properties.$heatmap_data).toBe(value);
  });

  it("redacts $external_click_url", () => {
    const properties = { $external_click_url: "https://api.example.com/api/public/share/tok_secret/image.png" };
    scrubEventUrls(properties);
    expect(properties.$external_click_url).toBe(
      "https://api.example.com/api/public/share/REDACTED/image.png",
    );
  });

  it("redacts the attributes of $elements, which $dead_click sends beside the chain", () => {
    const properties: Record<string, unknown> = {
      $elements: [
        { tag_name: "a", $el_text: "x?token=1", attr__href: "/reset-password?token=tok_secret", nth_child: 1, classes: ["a"] },
        null,
      ],
    };
    scrubEventUrls(properties);
    expect(properties.$elements).toEqual([
      { tag_name: "a", $el_text: "x?token=1", attr__href: "/reset-password?token=REDACTED", nth_child: 1, classes: ["a"] },
      null,
    ]);
  });

  it("does not throw on missing properties", () => {
    expect(() => scrubEventUrls(undefined)).not.toThrow();
  });
});

const REPORT = "https://postory.io/share/tok_secret?view=1&session_id=cs_secret";
const CLEAN_REPORT = "https://postory.io/share/REDACTED?view=1&session_id=REDACTED";

describe("scrubEvent", () => {
  // What the analytics library builds for a person's first event (analytics-persistence, session-props).
  const person = (url: string, path: string) => ({
    $initial_current_url: url,
    $initial_pathname: path,
    $initial_referrer: url,
    $initial_host: "postory.io",
    $initial_utm_source: null,
    $current_url: url,
    $pathname: path,
    $referrer: "$direct",
  });
  const raw = () => person(REPORT, "/share/tok_secret");
  const clean = person(CLEAN_REPORT, "/share/REDACTED");

  it("redacts event-level and nested $set and $set_once", () => {
    const event = {
      event: "shared_page_viewed",
      properties: { $set: raw(), $set_once: raw(), token: "phc_x" },
      $set: { ...raw(), email: "a@b.c" },
      $set_once: raw(),
    };
    scrubEvent(event);
    expect(event).toEqual({
      event: "shared_page_viewed",
      properties: { $set: clean, $set_once: clean, token: "phc_x" },
      $set: { ...clean, email: "a@b.c" },
      $set_once: clean,
    });
  });

  it("redacts the page href nested in each $web_vitals metric and keeps the rest of it", () => {
    const url = REPORT;
    const clean = CLEAN_REPORT;
    const properties: Record<string, unknown> = {
      $current_url: url,
      $web_vitals_LCP_event: { name: "LCP", value: 12.5, $current_url: url, attribution: { target: "#a" } },
      $web_vitals_INP_event: { name: "INP", $current_url: url, navigationURL: url, $session_id: "s1" },
      $web_vitals_CLS_event: null,
      $web_vitals_LCP_value: 12.5,
    };

    scrubEvent({ properties });

    expect(properties).toEqual({
      $current_url: clean,
      $web_vitals_LCP_event: { name: "LCP", value: 12.5, $current_url: clean, attribution: { target: "#a" } },
      $web_vitals_INP_event: { name: "INP", $current_url: clean, navigationURL: clean, $session_id: "s1" },
      $web_vitals_CLS_event: null,
      $web_vitals_LCP_value: 12.5,
    });
  });

  it("redacts an exception: document-URL frames, stack text, messages, referrer", () => {
    const stack = (url: string) => `TypeError: x\n    at f (${url}:12:34)\n    at ${url}:5:6\ng@${url}:7:8`;
    const exception = (url: string, path: string) => ({
      $exception_list: [
        {
          type: "Error",
          value: `Failed to load ${url}, then ${path} again`,
          stacktrace: { frames: [{ filename: url, lineno: 12 }, { filename: "https://postory.io/_next/static/chunks/app/%5Blang%5D/r/%5Btoken%5D/page-1.js" }] },
        },
      ],
      $exception_message: `qa ${path}`,
      console_args: `{"url":"${url}","path":"${path}?x=1"}`,
      error_stack: stack(url),
      raw_stack: stack(url),
      error_filename: url,
      referrer: url,
    });
    const event = { properties: exception(REPORT, "/api/public/review/tok_secret") };
    scrubEvent(event);
    expect(event.properties).toEqual(exception(CLEAN_REPORT, "/api/public/review/REDACTED"));
  });

  it.each(
    SENSITIVE_PATH_RES.map((re) =>
      re.source.replace(/^\^\(|\)\[.*$/g, "").replace(/\\\//g, "/").replace("(?:review|share|chat)", "review"),
    ),
  )(
    "redacts %s inside text",
    (prefix) => {
      const event = { properties: { text: `GET ${prefix}tok_secret failed (${prefix}tok_secret/part)` } };
      scrubEvent(event);
      expect(event.properties.text).toBe(`GET ${prefix}REDACTED failed (${prefix}REDACTED/part)`);
    },
  );

  it("redacts console messages of a replay snapshot and leaves its other entries alone", () => {
    const console_ = (url: string) => ({
      type: 6,
      data: { plugin: "rrweb/console@1", payload: { level: "warn", payload: [`"at ${url}"`], trace: [`f (${url}:1:2)`] } },
    });
    const dom = { type: 3, data: { text: REPORT } };
    const event = { event: "$snapshot", properties: { $snapshot_data: [console_(REPORT), dom, null] } };
    scrubEvent(event);
    expect(event.properties.$snapshot_data).toEqual([console_(CLEAN_REPORT), { type: 3, data: { text: REPORT } }, null]);
  });

  // What the analytics library sends from the OAuth callbacks (the owner's read): the same
  // places, with fake values.
  it("redacts an OAuth return in $web_vitals, the session's referrer and an exception's referrer", () => {
    const back = (code: string) => `https://postory.io/auth/x/callback?state=${code}&code=${code}`;
    const google = (token: string) => `https://postory.io/auth/google/callback#access_token=${token}&state=${token}`;
    const make = (secret: string) => ({
      properties: {
        $session_entry_referrer: back(secret),
        $web_vitals_FCP_event: { name: "FCP", $current_url: google(secret) },
        referrer: back(secret),
      },
    });
    const event = make("s_secret");
    scrubEvent(event);
    expect(event).toEqual(make("REDACTED"));
  });

  it("leaves an event without a credential byte-identical", () => {
    const make = () => ({
      event: "x",
      properties: {
        $current_url: "https://postory.io/tools/hashtags?username=x",
        $host: "postory.io",
        $referrer: "$direct",
        token: "phc_x",
        checkout_session_id: "cs_live_1",
        code: "network",
        title: "Ready? 5/5 (see https://postory.io/blog?utm_source=x), /pricing",
        list: ["a/b", 1, null, undefined, { path: "/help/rules" }],
        stack: "at f (https://postory.io/_next/static/chunks/a.js:1:2)",
      },
      $set_once: { $initial_current_url: "https://postory.io/pricing?plan=pro#faq" },
    });
    const event = make();
    scrubEvent(event);
    expect(event).toEqual(make());
  });

  it.each([null, undefined, {}, { properties: undefined }])("does not throw on %s", (event) => {
    expect(() => scrubEvent(event)).not.toThrow();
  });

  it("stops on a circular event", () => {
    const properties: Record<string, unknown> = { url: REPORT };
    properties.self = properties;
    scrubEvent({ properties });
    expect(properties.url).toBe(CLEAN_REPORT);
  });
});

describe("scrubStoredPersonInfo", () => {
  it("re-registers the stored first href and referrer redacted, once", () => {
    const props: Record<string, unknown> = { $initial_person_info: { u: REPORT, r: REPORT } };
    const register = vi.fn((next: Record<string, unknown>) => Object.assign(props, next));
    scrubStoredPersonInfo({ props, register });
    scrubStoredPersonInfo({ props, register });
    expect(register).toHaveBeenCalledTimes(1);
    expect(props.$initial_person_info).toEqual({ u: CLEAN_REPORT, r: CLEAN_REPORT });
  });

  it.each([
    ["a plain first page", { $initial_person_info: { u: "https://postory.io/pricing", r: "$direct" } }],
    ["no referrer", { $initial_person_info: { u: "https://postory.io/" } }],
    ["nothing stored", {}],
  ])("leaves %s alone", (_label, props) => {
    const register = vi.fn();
    scrubStoredPersonInfo({ props, register });
    scrubStoredPersonInfo(undefined);
    expect(register).not.toHaveBeenCalled();
  });
});

describe("scrubReplayRequest", () => {
  it("redacts url as well as name and keeps every other field", () => {
    expect(
      scrubReplayRequest({
        name: "https://postory.io/verify-email?token=abc",
        url: "https://postory.io/verify-email?token=abc",
        entryType: "resource",
        duration: 12,
        isInitial: true,
      }),
    ).toEqual({
      name: "https://postory.io/verify-email?token=REDACTED",
      url: "https://postory.io/verify-email?token=REDACTED",
      entryType: "resource",
      duration: 12,
      isInitial: true,
    });
  });

  // The recorder drops a request whose mask result is nullish.
  it.each([
    ["a paint entry", { name: "first-contentful-paint" }],
    ["a server timing", { name: "cfRequestDuration" }],
    ["an empty name", { name: "" }],
    ["an unparsable URL", { name: "http://[::bad" }],
    ["no name", {}],
  ])("returns %s unchanged", (_label, request) => {
    expect(scrubReplayRequest(request)).toEqual(request);
  });

  // Setting a mask switches off product analytics' own payload scrubbing.
  it("never lets a request or response body through", () => {
    expect(
      scrubReplayRequest({ name: "/api/x", requestBody: "password=1", responseBody: "{}" }),
    ).toEqual({ name: "/api/x", requestBody: "REDACTED", responseBody: "REDACTED" });
  });
});

describe("scrubReplayAttribute", () => {
  const PAGE = REPORT;

  it.each(["href", "src", "rr_src", "action", "formaction", "xlink:href", "background", "data", "poster", "content"])(
    "redacts a credential URL in %s",
    (name) => {
      expect(scrubReplayAttribute(name, `${PAGE}#section-2`)).toBe(
        `${CLEAN_REPORT}#section-2`,
      );
      expect(scrubReplayAttribute(name, "/api/auth/verify-email/tok_secret")).toBe(
        "/api/auth/verify-email/REDACTED",
      );
    },
  );

  it("redacts a page URL rrweb resolved into an inline style, and only there", () => {
    const gradient = "https://postory.io/auth/google/callback?state=s_secret&scope=https://a/#g1";
    expect(
      scrubReplayAttribute("style", `color: red; fill: var(--x, url("${gradient}")); mask: url(/a.svg#m)`),
    ).toBe(
      'color: red; fill: var(--x, url("https://postory.io/auth/google/callback?state=REDACTED&scope=https://a/#g1")); mask: url(/a.svg#m)',
    );
  });

  it.each([
    ["href", "https://postory.io/pricing"],
    ["href", "https://postory.io/tools/hashtags?username=x#check"],
    ["href", "https://postory.io/_next/static/chunks/a.css?dpl=1"],
    ["src", "https://postory.io/_next/image?url=%2Fa.png&w=640&q=75"],
    ["src", "data:image/svg+xml;utf8,<svg a='?token=x'/>"],
    ["content", "width=device-width, initial-scale=1"],
    ["content", "Plan a week? #1 tool, state=open"],
    ["style", "background-image: url(https://postory.io/a.png?w=1)"],
    ["style", "fill: url(#g1)"],
    ["_cssText", ".a { background: url(https://postory.io/a.png?token=x) }"],
    ["class", "token=x ?code=1"],
    ["href", "http://[::bad?token=x"],
    ["href", ""],
  ])("returns %s=%s byte-identical", (name, value) => {
    expect(scrubReplayAttribute(name, value)).toBe(value);
  });
});
