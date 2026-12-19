/** The inline script that settles the reader's language, run against a pretend browser. */
import { describe, expect, it, vi } from "vitest";

import { LOCALE_BOOT_SCRIPT } from "./localeBootScript";

function visit(url: string, { languages = ["en-US"], cookie = "", lang = "en", keepsCookies = true, referrer = "" } = {}) {
  const at = new URL(url, "https://postory.io");
  const jar = new Map(cookie ? [cookie.split("=") as [string, string]] : []);
  const stored = new Map<string, string>();
  const document = {
    referrer,
    documentElement: { lang },
    get cookie() {
      return [...jar].map((pair) => pair.join("=")).join("; ");
    },
    set cookie(value: string) {
      const [name, text] = value.split(";")[0].split("=");
      if (keepsCookies) jar.set(name, text);
    },
  };
  const location = {
    pathname: at.pathname, search: at.search, hash: at.hash, protocol: at.protocol, replace: vi.fn(), reload: vi.fn(),
  };
  const sessionStorage = {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => void stored.set(key, value),
    removeItem: (key: string) => void stored.delete(key),
  };
  const run = () =>
    new Function("document", "location", "navigator", "sessionStorage", LOCALE_BOOT_SCRIPT)(document, location, { languages }, sessionStorage);
  run();
  return { run, document, saved: () => jar.get("postory_locale"), opened: location.replace.mock.calls[0]?.[0], reload: location.reload };
}

describe("the reader's language", () => {
  it("is the browser's first one we have, English when we have none of them", () => {
    expect(visit("/app", { languages: ["sv-SE", "de-AT", "es"] }).saved()).toBe("de");
    expect(visit("/app", { languages: ["sv-SE"] }).saved()).toBe("en");
    // Our Chinese is simplified: a reader of the traditional script is not sent to it.
    expect(visit("/app", { languages: ["zh-CN"] }).saved()).toBe("zh");
    expect(visit("/app", { languages: ["zh-TW", "en"] }).saved()).toBe("en");
  });

  it("is the address's when it names one, over the saved and the browser's", () => {
    const page = visit("/es/pricing", { languages: ["de"], cookie: "postory_locale=de", lang: "es" });
    expect(page.saved()).toBe("es");
    expect(page.opened).toBeUndefined();
  });

  it("is the saved one over the browser's", () => {
    expect(visit("/pricing", { languages: ["de"], cookie: "postory_locale=en" }).opened).toBeUndefined();
  });
});

describe("opening the page in it", () => {



  it("reloads an app page drawn in another language, once", () => {
    const page = visit("/calendar", { languages: ["de"] });
    page.run();
    expect(page.reload).toHaveBeenCalledTimes(1);
  });

  it("never reloads a browser that keeps no cookie", () => {
    expect(visit("/calendar", { languages: ["de"], keepsCookies: false }).reload).not.toHaveBeenCalled();
  });
});
