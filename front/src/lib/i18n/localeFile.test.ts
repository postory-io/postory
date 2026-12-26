import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { reportFetchNetworkFailure } from "@/services/apiRetry";
import { server } from "@/test/msw/server";

vi.unmock("./localeFile");
vi.mock("@/services/apiRetry", async (original) => ({
  ...(await original<typeof import("@/services/apiRetry")>()),
  reportFetchNetworkFailure: vi.fn(),
}));

import { readLocaleFile } from "./localeFile";

const url = () => new URL("/_next/static/media/uk.abc.json", window.location.href);
const answer = (response: () => Response) => server.use(http.get("*/_next/static/media/uk.abc.json", response));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(reportFetchNetworkFailure).mockClear();
});

describe("a language's file", () => {
  it("is fetched in a browser", async () => {
    answer(() => HttpResponse.json({ "a.b": "Так" }));
    expect(await readLocaleFile("uk.json", url)).toEqual({ "a.b": "Так" });
  });

  it("is read from disk on the server, and never fetched", async () => {
    vi.stubGlobal("window", undefined);
    const lines = await readLocaleFile<Record<string, string>>("public/uk.json", () => {
      throw new Error("no URL is asked on the server");
    });
    expect(Object.keys(lines).length).toBeGreaterThan(100);
  });

  it("missing at its URL rejects with the status, no network report", async () => {
    answer(() => new HttpResponse(null, { status: 404 }));
    await expect(readLocaleFile("uk.json", url)).rejects.toThrow("404");
    expect(reportFetchNetworkFailure).not.toHaveBeenCalled();
  });

  // One lost request left the page in English for the whole visit.
  it("lost to a blip is asked for again, with no report", async () => {
    let asked = 0;
    answer(() => (++asked === 1 ? HttpResponse.error() : HttpResponse.json({ "a.b": "Так" })));
    expect(await readLocaleFile("uk.json", url)).toEqual({ "a.b": "Так" });
    expect(asked).toBe(2);
    expect(reportFetchNetworkFailure).not.toHaveBeenCalled();
  });

  it("cut every time goes once through the reporter that drops a page being left", async () => {
    let asked = 0;
    answer(() => {
      asked++;
      return HttpResponse.error();
    });
    await expect(readLocaleFile("uk.json", url)).rejects.toBeInstanceOf(TypeError);
    expect(asked).toBe(3);
    expect(reportFetchNetworkFailure).toHaveBeenCalledTimes(1);
  });
});
