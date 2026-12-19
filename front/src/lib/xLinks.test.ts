/** X recognized URL parity for root-link pricing and optional move. */
import { describe, expect, test } from "vitest";

import { containsLink, extractLinks, stripLinks, xLinkInMain } from "./xLinks";

describe("containsLink", () => {
  // Every call site passes a possibly-empty draft body.
  test.each([
    ["null", null],
    ["undefined", undefined],
    ["empty string", ""],
  ])("%s is not a link and does not throw", (_label, input) => {
    expect(containsLink(input)).toBe(false);
  });

  // The two explicit forms X auto-links.
  test.each([
    "https://x.com/a/status/1",
    "http://a.com",
    "www.postory.io",
    "check this www.postory.io/blog out",
  ])("%s is detected", (input) => {
    expect(containsLink(input)).toBe(true);
  });

  // Bare domains, with and without a path/query, are what most drafts carry.
  test.each(["postory.io", "postory.io/blog/x?a=1", "go to postory.io now"])(
    "bare domain %s is detected",
    (input) => {
      expect(containsLink(input)).toBe(true);
    },
  );

  // The `i` flag: users type domains in title case constantly.
  test("detection is case-insensitive", () => {
    expect(containsLink("Postory.IO")).toBe(true);
  });

  // P0. The curated TLD allowlist is the only thing that keeps the composer
  // usable for developers. `.js`, `.tsx`, `.py` and a version number must all pass.
  test.each(["node.js", "index.tsx", "v2.0", "app.config.json", "1.5x faster"])(
    "%s is not treated as a link",
    (input) => {
      expect(containsLink(input)).toBe(false);
    },
  );

  // P0. The `(?<![@\w])` lookbehind: an email address is not a link, and
  // blocking every draft that mentions an email would be a support ticket a day.
  test("an email address is not a link", () => {
    expect(containsLink("mail me at bob@postory.io")).toBe(false);
  });

  // The trailing `\b`: the TLD must end the token.
  test("a TLD that continues into another word is not a link", () => {
    expect(containsLink("wordpostory.iowa")).toBe(false);
  });

  // A bare domain at index 0 has no preceding character, so the lookbehind
  // cannot fire. Documents that "abcpostory.io" IS matched (start of string).
  test("a bare domain at the start of the string is detected", () => {
    expect(containsLink("abcpostory.io")).toBe(true);
  });

  // The known, accepted false positive: `.so` is an allowlisted TLD, so a
  // missing space after a full stop reads as a domain. Changing this is a product
  // decision (drop `.so`, or require a space), never a silent refactor.
  test("a missing space before a capital S is a KNOWN false positive", () => {
    expect(containsLink("Finished the draft.So I posted it")).toBe(true);
  });

  // P0. Regression guard for the two-RegExp design: if `containsLink` ever
  // used the global instance, every second call on the same string would flip.
  test("repeated calls on the same string agree", () => {
    const text = "read postory.io/blog for more";
    expect(containsLink(text)).toBe(true);
    expect(containsLink(text)).toBe(true);
    expect(containsLink(text)).toBe(true);
  });
});

// Mirrors X's own extractor, twitter-text 3.x (extractUrls, no
// protocol needed). Since twitter/twitter-text (2018, "Extract urls
// with a ccTLD but without a protocol/path") a bare one-label ccTLD domain IS a
// link — conformance/extract.yml "Extract short URLs without protocol on ccTLD
// domains without path": twitter.jp, it.so, foo.jp. The older invalidShortDomain
// rule (only co/tv) is gone, so "run qa.sh" stays blocked: X would link it.
describe("matches twitter-text's extractUrls", () => {
  test.each([
    "run qa.sh",
    "twitter.jp",
    "it.so",
    "postory.com",
    "app.postory.io",
    "qa.sh/path",
    "t.co/x",
    "example.co",
    "example.tv",
    "https://qa.sh",
  ])("%s is a link, as X links it", (input) => {
    expect(containsLink(input)).toBe(true);
  });

  test.each([
    "node.js",
    "john.doe.jp@mail.com",
    "user@example.com",
    "write to a.co.uk@x.com",
    "first.last.io@postory.io today",
  ])("%s is not a link, as X does not link it", (input) => {
    expect(containsLink(input)).toBe(false);
  });

  test("an email beside a real link still yields only the link", () => {
    expect(extractLinks("john.doe.jp@mail.com or postory.io")).toEqual(["postory.io"]);
  });
});

// twitter-text 3.1.0's preceding-character rules for a URL
// without protocol: validUrlPrecedingChars (not after a letter, digit, @, $, #)
// and invalidUrlWithoutProtocolPrecedingChars (not after - _ . /). Without the
// second set the domain of "john@my-company.com" read as the link "company.com",
// and "move the link to a reply" cut it out of the address. Every expectation
// here was checked against twitter-text's own extractUrls.
describe("no part of an email address is a link (twitter-text preceding chars)", () => {
  const emails = [
    "john@my-company.com",
    "john@mail.company.com",
    "a_b@x-y.co.uk",
    "write to john@my-company.com today",
    "john+tag@my-company.com",
    "a.co+news@mail.com",
    "john@www.company.com",
  ];

  test.each(emails)("%s holds no link", (input) => {
    expect(containsLink(input)).toBe(false);
    expect(extractLinks(input)).toEqual([]);
  });

  test.each(emails)("stripLinks leaves %s whole", (input) => {
    expect(stripLinks(input)).toBe(input);
  });

  test("an email beside a real link: only the link moves", () => {
    const body = "mail john@my-company.com or see postory.io";
    expect(extractLinks(body)).toEqual(["postory.io"]);
    expect(stripLinks(body)).toBe("mail john@my-company.com or see");
  });

  test.each(["foo/postory.io", "...postory.io", "#postory.io", "$postory.io"])(
    "%s is not a link, as X does not link it",
    (input) => {
      expect(containsLink(input)).toBe(false);
    },
  );

  test.each([
    ["x-postory.io", "x-postory.io"],
    ["(postory.io)", "postory.io"],
    ["see:postory.io", "postory.io"],
    ["e.g.postory.io", "e.g.postory.io"],
    ["foo.bar-baz.com", "foo.bar-baz.com"],
  ])("%s still yields %s, as X links it", (input, expected) => {
    expect(extractLinks(input)).toEqual([expected]);
  });
});

describe("extractLinks", () => {
  test.each([
    ["null", null],
    ["undefined", undefined],
    ["empty string", ""],
  ])("%s yields no links", (_label, input) => {
    expect(extractLinks(input)).toEqual([]);
  });

  // Source order preserved and trailing sentence punctuation trimmed, so
  // the reply part reads as a clean list of URLs.
  test("returns every link in source order with sentence punctuation trimmed", () => {
    expect(extractLinks("See https://a.io/x. Also b.co!")).toEqual(["https://a.io/x", "b.co"]);
  });

  // The full trailing-punctuation set. A link at the end of a parenthetical
  // or a list item must not carry the bracket into the reply.
  test.each([
    ["https://a.io/x)", "https://a.io/x"],
    ["https://a.io/x]", "https://a.io/x"],
    ["https://a.io/x;", "https://a.io/x"],
    ["https://a.io/x:", "https://a.io/x"],
    ["https://a.io/x,", "https://a.io/x"],
    ["https://a.io/x?", "https://a.io/x"],
    ["https://a.io/x!.", "https://a.io/x"],
  ])("%s extracts as %s", (input, expected) => {
    expect(extractLinks(input)).toEqual([expected]);
  });

  // P0. The global RegExp is shared module state. Interleaving the predicate
  // and the extractor must not move `lastIndex`.
  test("interleaved containsLink / extractLinks calls never disagree", () => {
    const text = "grab it at postory.io/pricing today";
    expect(containsLink(text)).toBe(true);
    const first = extractLinks(text);
    const second = extractLinks(text);
    expect(first).toEqual(["postory.io/pricing"]);
    expect(second).toEqual(first);
    expect(containsLink(text)).toBe(true);
  });
});

describe("stripLinks", () => {
  test.each([
    ["null", null],
    ["undefined", undefined],
  ])("%s becomes an empty string", (_label, input) => {
    expect(stripLinks(input)).toBe("");
  });

  // The leftover double space is collapsed, otherwise the rewritten part 1
  // ships with visible gaps where the link used to be.
  test("removes the link and collapses the whitespace it left behind", () => {
    expect(stripLinks("Read  https://a.io/x  now")).toBe("Read now");
  });

  // multi-line drafts: trailing spaces before a newline are dropped and a
  // run of blank lines is capped at one, so removing a link on its own line does
  // not leave a hole in the post.
  test("tidies trailing spaces and caps blank-line runs", () => {
    const body = "Intro line   \n\n\n\nhttps://a.io/x\n\n\n\nOutro line";
    expect(stripLinks(body)).toBe("Intro line\n\nOutro line");
  });

  // P0. A body that is ONLY a link strips to "". `convertLinkToThread` feeds
  // this into part 1, and an empty part 1 is a publish failure — so the caller has
  // to guard, and this test is what documents that obligation.
  test("a body that is only a link strips to nothing", () => {
    expect(stripLinks("https://a.io/x")).toBe("");
    expect(stripLinks("  postory.io  ")).toBe("");
  });

  // The round trip the "move link to reply" fix depends on: nothing that
  // was extracted may survive in the remaining text.
  test("round trip leaves no extracted link behind", () => {
    const body = "buy at postory.io/x today";
    const links = extractLinks(body);
    const remaining = stripLinks(body);
    expect(links).toEqual(["postory.io/x"]);
    for (const link of links) expect(remaining).not.toContain(link);
    expect(remaining).toBe("buy at today");
  });

  // Two links in one body: both extracted in order, both stripped.
  test("handles two links in one body", () => {
    const body = "first https://a.io/one then b.co/two end";
    expect(extractLinks(body)).toEqual(["https://a.io/one", "b.co/two"]);
    expect(stripLinks(body)).toBe("first then end");
  });

  // The deliberate asymmetry: `stripLinks` removes the trailing full stop
  // (the raw match included it) while `extractLinks` trims it off the result.
  test("preserves sentence punctuation outside the recognized URL span", () => {
    const body = "See https://a.io/x.";
    expect(containsLink(body)).toBe(true);
    expect(extractLinks(body)).toEqual(["https://a.io/x"]);
    expect(stripLinks(body)).toBe("See .");
  });
});

describe("engine compatibility", () => {
  // P0 REGRESSION. The detector used to compile a `(?<![@\w])` lookbehind
  // at module scope, which throws `SyntaxError: Invalid regular expression:
  // invalid group specifier name` on Safari < 16.4 while `browserslist` here
  // still declares `safari >= 15`. Because the throw happens on import, it took
  // out the whole chunk — the composer never loaded on those browsers. Nothing
  // in a type check or in the behavioural tests above can catch that, so pin the
  // absence of the syntax itself.
  test("compiles no lookbehind — it breaks Safari below 16.4", async () => {
    const source = await import("node:fs/promises").then((fs) =>
      fs.readFile(new URL("./xLinks.ts", import.meta.url), "utf8"),
    );
    const code = source.replace(/^\s*(?:\/\/.*|\*.*|\/\*.*)$/gm, "");
    expect(code).not.toMatch(/\(\?<[=!]/);
  });
});

describe("xLinkInMain — each X account's own main post (the composer's and the list card's check)", () => {
  const connectors = [
    { id: "x-1", platform: "x" },
    { id: "x-2", platform: "x" },
    { id: "th-1", platform: "threads" },
  ];
  const copies: Record<string, string> = {
    "x-1": "Read more today", // the link moved to its reply
    "x-2": "See example.com",
    "th-1": "See example.com",
  };

  test("blocks when any X account's own part 1 holds a link", () => {
    expect(xLinkInMain(["x-1", "x-2"], connectors, (id) => copies[id])).toBe(true);
  });

  test("passes an X account whose version moved the link out, and a link on another network", () => {
    expect(xLinkInMain(["x-1", "th-1"], connectors, (id) => copies[id])).toBe(false);
  });

  test("an account it does not know is no X account", () => {
    expect(xLinkInMain(["gone"], connectors, () => "example.com")).toBe(false);
  });
});


describe("full X TLD list and span-safe move", () => {
  test.each(["example.pl", "example.ru", "www.example.pl/path", "https://example.ru/path?q=1"])("recognizes %s", (url) => {
    expect(containsLink(url)).toBe(true)
    expect(extractLinks(`Read ${url}.`)).toEqual([url])
  })
  test("moves a standalone domain without changing the same domain in an email", () => {
    const body = "mail me at a@example.pl; link example.pl"
    expect(extractLinks(body)).toEqual(["example.pl"])
    expect(stripLinks(body)).toBe("mail me at a@example.pl; link")
    expect(containsLink("mail me at a@example.pl")).toBe(false)
  })
})
