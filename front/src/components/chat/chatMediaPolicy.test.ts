/**
 * The chat renders markdown the MODEL wrote, and the model reads
 * attacker-reachable text (crawled pages, web search). An
 * auto-loading `<img>`/`<video>`/`<iframe>` pointed at a host the attacker owns
 * is a zero-click exfiltration channel: the fetch happens on render and the
 * conversation lands in their access log.
 *
 * These cases pin the boundary. The failure they exist to catch is a *silent*
 * one — a widened host match, or a new branch that forwards `src` straight to
 * an element, both of which look fine on screen.
 */
import { describe, expect, it } from "vitest";

import { classifyChatMedia, isVideoSrc, mediaKindOf } from "./chatMediaPolicy";

describe("classifyChatMedia — hosts that may auto-load", () => {
  it.each([
    ["an X help-centre glyph", "https://help.x.com/content/dam/plus.png"],
    ["an X media host", "https://pbs.twimg.com/media/abc.jpg"],
    ["a Threads/IG CDN", "https://scontent-fra3-1.cdninstagram.com/v/t51/x.jpg"],
    ["a Facebook CDN", "https://static.xx.fbcdn.net/rsrc.php/y.png"],
    ["a Bluesky CDN", "https://cdn.bsky.app/img/avatar/plain/did/abc@jpeg"],
    ["a YouTube thumbnail", "https://i.ytimg.com/vi/abc/hqdefault.jpg"],
  ])("renders an <img> for %s", (_label, src) => {
    expect(classifyChatMedia(src)).toEqual({ kind: "image", src });
  });

  it("renders a same-origin relative path as an image", () => {
    expect(classifyChatMedia("/images/hero.png")).toEqual({
      kind: "image",
      src: "/images/hero.png",
    });
  });

  it("allows loopback over http so local dev and the e2e MinIO stand-in still render", () => {
    const src = "http://minio.e2e.localhost:9000/postory-media/kb/1.png";
    expect(classifyChatMedia(src)).toEqual({ kind: "image", src });
  });
});

describe("classifyChatMedia — the exfiltration channel", () => {
  it("does NOT auto-load an attacker host: inert link, hostname exposed", () => {
    const src = "https://attacker.tld/x?d=the-whole-conversation";
    expect(classifyChatMedia(src)).toEqual({
      kind: "link",
      href: src,
      host: "attacker.tld",
    });
  });

  it("does not auto-load an attacker VIDEO either — the .mp4 branch is not a bypass", () => {
    expect(classifyChatMedia("https://attacker.tld/leak.mp4?d=secret")).toMatchObject({
      kind: "link",
      host: "attacker.tld",
    });
  });

  it("is not fooled by an allowlisted host appearing elsewhere in the URL", () => {
    expect(
      classifyChatMedia("https://postory.io.attacker.tld/x?d=secret"),
    ).toMatchObject({ kind: "link", host: "postory.io.attacker.tld" });
    expect(classifyChatMedia("https://attacker.tld/postory.io/x.png")).toMatchObject({
      kind: "link",
      host: "attacker.tld",
    });
  });

  it("treats a protocol-relative URL as foreign, not as a same-origin path", () => {
    // `//host/x` looks like a path but resolves to another origin. It is not
    // taken by the relative-path branch, and it has no scheme of its own, so it
    // ends up as inert text rather than an <img> on attacker.tld.
    expect(classifyChatMedia("//attacker.tld/x.png")).toEqual({
      kind: "text",
      raw: "//attacker.tld/x.png",
    });
  });

  it.each([
    ["javascript:", "javascript:alert(1)"],
    ["data:", "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4="],
    ["plain http off-loopback", "http://attacker.tld/x.png"],
    ["not a URL at all", "not a url"],
  ])("refuses to make %s clickable — renders as text", (_label, src) => {
    expect(classifyChatMedia(src)).toEqual({ kind: "text", raw: src });
  });

  it("renders nothing for an empty src", () => {
    expect(classifyChatMedia("")).toBeNull();
    expect(classifyChatMedia("   ")).toBeNull();
    expect(classifyChatMedia(undefined)).toBeNull();
  });
});

describe("classifyChatMedia — players", () => {
  it("never embeds a YouTube link: it stays an inert link, no iframe", () => {
    expect(
      classifyChatMedia("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
    ).toMatchObject({ kind: "link", host: "www.youtube.com" });
  });



  it("keeps audio on an untrusted host an inert link", () => {
    expect(classifyChatMedia("https://attacker.tld/x.mp3?d=secret")).toMatchObject({
      kind: "link",
      host: "attacker.tld",
    });
  });

  it("keeps a file in somebody else's r2.dev bucket an inert link: anyone may open a bucket there", () => {
    expect(classifyChatMedia("https://pub-0123abcd.r2.dev/x.png?d=secret")).toMatchObject({
      kind: "link",
      host: "pub-0123abcd.r2.dev",
    });
  });
});

describe("mediaKindOf", () => {
  it.each([
    ["https://cdn.example/a/clip.mp4", "video"],
    ["https://cdn.example/a/song.mp3?sig=1", "audio"],
    ["https://cdn.example/a/pic.JPEG", "image"],
    ["https://cdn.example/a/page", null],
    ["https://cdn.example/mp4?f=a.mp4", null],
    ["not a url", null],
  ])("%s plays as %s", (url, kind) => {
    expect(mediaKindOf(url)).toBe(kind);
  });
});

describe("isVideoSrc", () => {
  it.each([
    "https://x.test/a.mp4",
    "https://x.test/a.webm?v=1",
    "https://x.test/a.mov#t=1",
  ])("treats %s as video", (src) => {
    expect(isVideoSrc(src)).toBe(true);
  });

  it("does not treat an image as video", () => {
    expect(isVideoSrc("https://x.test/a.png")).toBe(false);
  });
});
