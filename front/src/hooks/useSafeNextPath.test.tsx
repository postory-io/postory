/**
 * `?next=` is attacker-controlled: it arrives on `/login` and `/register` from a
 * link anyone can craft and send. Everything this hook returns is handed to a
 * navigation, so every row here is an open-redirect case, not a formatting one.
 *
 * Control characters are included because browsers strip them while parsing a
 * URL, which can turn an apparently internal path into a protocol-relative one.
 */
import { describe, expect, it } from "vitest";

import { renderHook } from "@/test/render";
import { setSearchParams } from "@/test/setup";

import { useSafeNextPath } from "./useSafeNextPath";

function nextPathFor(query: string): string | null {
  setSearchParams(query);
  return renderHook(() => useSafeNextPath()).result.current;
}

describe("useSafeNextPath", () => {
  it("returns null with no ?next, so the caller keeps its own default landing page", () => {
    expect(nextPathFor("")).toBeNull();
  });

  it("honours an internal path — the funnel's whole purpose", () => {
    expect(nextPathFor("next=/media")).toBe("/media");
  });

  it("keeps the query string of an internal path (calendar deep links carry ?view=)", () => {
    expect(nextPathFor("next=/app/calendar?view=list")).toBe("/app/calendar?view=list");
  });

  it("rejects an absolute external URL", () => {
    expect(nextPathFor("next=https://evil.com")).toBeNull();
  });

  it("rejects a protocol-relative URL — //host is external in every browser", () => {
    expect(nextPathFor("next=//evil.com")).toBeNull();
  });

  it("rejects a percent-encoded //, because get() decodes before we validate", () => {
    // The encoded form is what survives a copy-paste through a mail client, so
    // the `//` guard has to see the DECODED value or it never fires.
    expect(nextPathFor("next=%2F%2Fevil.com")).toBeNull();
  });

  it("rejects backslashes — IE/Edge normalise /\\host to //host", () => {
    expect(nextPathFor("next=/\\evil.com")).toBeNull();
  });

  it("rejects an empty next=, which would otherwise navigate to ''", () => {
    expect(nextPathFor("next=")).toBeNull();
  });

  it("rejects a javascript: URL — an XSS sink if it reached location.href", () => {
    expect(nextPathFor("next=javascript:alert(1)")).toBeNull();
  });

  it("rejects a relative path with no leading slash", () => {
    // "evil.com" resolved against /login would still be same-origin, but the
    // contract is "absolute internal path" and callers assume it.
    expect(nextPathFor("next=evil.com")).toBeNull();
  });

  it("rejects a data: URL", () => {
    expect(nextPathFor("next=data:text/html,<script>alert(1)</script>")).toBeNull();
  });

  describe("control-character bypass", () => {
    it("rejects a TAB-obfuscated protocol-relative path", () => {
      expect(nextPathFor("next=/%09/evil.com")).toBeNull();
    });

    it("rejects an LF-obfuscated protocol-relative path", () => {
      expect(nextPathFor("next=/%0A/evil.com")).toBeNull();
    });

    it("rejects a CR-obfuscated protocol-relative path", () => {
      expect(nextPathFor("next=/%0D/evil.com")).toBeNull();
    });
  });
});
