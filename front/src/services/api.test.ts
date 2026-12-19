/**
 * `apiRequest` — URL, headers, body, response parsing and error shaping.
 *
 * This is the single choke point every other service module routes through, so
 * a regression here is a regression in all 38 of them.
 *
 * Three harness facts, written down once so nobody rediscovers them:
 *  1. `api.ts` registers `pagehide`/`beforeunload`/`pageshow` at MODULE scope,
 *     so `isNavigatingAway` survives across tests in a file. Dispatching a
 *     `pageshow` event clears it (see `api.retry.test.ts`).
 *  2. The 700 ms retry sleep is real — retry cases need fake timers
 *     (`freezeAt()` + `advance(700)`) or each costs 700 ms of wall clock.
 *  3. the analytics library is mocked globally in `src/test/setup.ts` with
 *     `__loaded: false`; nothing is captured until a test flips it.
 */
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiRequest } from "./api";

import { nginxBadGateway } from "@/test/factories/errors";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

// The suite shares one container with the other FE suites, so a worker can be
// starved for seconds at a time. Nothing here touches a real network (MSW runs
// in-process), so a generous ceiling costs nothing and removes the only source
// of flakiness observed in this directory.
vi.setConfig({ testTimeout: 20_000 });

const ENDPOINT = "/api/foo";

/** A JSON body MSW will serialise. `unknown` would not satisfy its generic. */
type JsonBody = Record<string, unknown> | unknown[];

/** Serve `body` (with optional init) on GET /api/foo and record what arrived. */
function serve(body: JsonBody, init?: ResponseInit) {
  const requests = captureRequests();
  server.use(http.get(api(ENDPOINT), () => HttpResponse.json(body, init)));
  return requests;
}

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("getBaseUrl", () => {
  it("prefixes every endpoint with NEXT_PUBLIC_API_URL so a staging build talks to staging", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://api.x");
    const requests = captureRequests();
    server.use(http.get("https://api.x/api/foo", () => HttpResponse.json({ ok: true })));

    await apiRequest(ENDPOINT);

    const [req] = await requests.matching(ENDPOINT);
    expect(req.url).toBe("https://api.x/api/foo");
  });

  it("falls back to http://localhost:5551 when no API url is configured", async () => {
    // A missing env var must not produce "undefined/api/foo" — that fails as a
    // relative URL against the page origin and is invisible in dev.
    vi.stubEnv("NEXT_PUBLIC_API_URL", undefined as unknown as string);
    const requests = captureRequests();
    server.use(http.get("http://localhost:5551/api/foo", () => HttpResponse.json({ ok: true })));

    await apiRequest(ENDPOINT);

    const [req] = await requests.matching(ENDPOINT);
    expect(req.url).toBe("http://localhost:5551/api/foo");
  });
});

describe("auth header", () => {
  it("sends no Authorization header when no token is stored", async () => {
    const requests = serve({ ok: true });

    await apiRequest(ENDPOINT);

    const [req] = await requests.matching(ENDPOINT);
    expect(req.headers.authorization).toBeUndefined();
  });

  it("sends exactly `Bearer <token>` for the stored token", async () => {
    localStorage.setItem("auth_token", "abc");
    const requests = serve({ ok: true });

    await apiRequest(ENDPOINT);

    const [req] = await requests.matching(ENDPOINT);
    expect(req.headers.authorization).toBe("Bearer abc");
  });

  it("omits the bearer on skipAuth endpoints even when a token is stored (public routes must stay anonymous)", async () => {
    localStorage.setItem("auth_token", "abc");
    const requests = serve({ ok: true });

    await apiRequest(ENDPOINT, { skipAuth: true });

    const [req] = await requests.matching(ENDPOINT);
    expect(req.headers.authorization).toBeUndefined();
  });

  it("degrades to an anonymous request when localStorage throws (X in-app WebView)", async () => {
    const getItem = vi
      .spyOn(Storage.prototype, "getItem")
      .mockImplementation(() => {
        throw new DOMException("The operation is insecure.", "SecurityError");
      });
    const requests = serve({ ok: true });

    await expect(apiRequest(ENDPOINT)).resolves.toEqual({ ok: true });

    const [req] = await requests.matching(ENDPOINT);
    expect(req.headers.authorization).toBeUndefined();
    getItem.mockRestore();
  });
});

describe("request construction", () => {
  it("defaults to GET so a read never accidentally mutates", async () => {
    const requests = serve({ ok: true });

    await apiRequest(ENDPOINT);

    const [req] = await requests.matching(ENDPOINT);
    expect(req.method).toBe("GET");
  });

  it("merges custom headers alongside Content-Type (an X-Visitor-Id header)", async () => {
    const requests = serve({ ok: true });

    await apiRequest(ENDPOINT, { headers: { "X-Visitor-Id": "v1" } });

    const [req] = await requests.matching(ENDPOINT);
    expect(req.headers["x-visitor-id"]).toBe("v1");
    expect(req.headers["content-type"]).toBe("application/json");
  });

  it("lets a custom Content-Type win — customHeaders are spread AFTER the default", async () => {
    const requests = captureRequests();
    server.use(http.post(api(ENDPOINT), () => HttpResponse.json({ ok: true })));

    await apiRequest(ENDPOINT, {
      method: "POST",
      body: { a: 1 },
      headers: { "Content-Type": "text/plain" },
    });

    const [req] = await requests.matching(ENDPOINT);
    expect(req.headers["content-type"]).toBe("text/plain");
  });

  it("JSON-stringifies the body", async () => {
    const requests = captureRequests();
    server.use(http.post(api(ENDPOINT), () => HttpResponse.json({ ok: true })));

    await apiRequest(ENDPOINT, { method: "POST", body: { a: 1 } });

    const [req] = await requests.matching(ENDPOINT);
    expect(req.jsonBody).toEqual({ a: 1 });
    expect(req.textBody).toBeUndefined();
  });

  it("sends no body at all when none is given — never the string \"undefined\"", async () => {
    const requests = captureRequests();
    server.use(http.post(api(ENDPOINT), () => HttpResponse.json({ ok: true })));

    await apiRequest(ENDPOINT, { method: "POST" });

    const [req] = await requests.matching(ENDPOINT);
    expect(req.jsonBody).toBeUndefined();
    expect(req.textBody).toBeUndefined();
  });

  it("sends an empty object body — the Pydantic request model requires a JSON object", async () => {
    const requests = captureRequests();
    server.use(http.post(api(ENDPOINT), () => HttpResponse.json({ ok: true })));

    await apiRequest(ENDPOINT, { method: "POST", body: {} });

    const [req] = await requests.matching(ENDPOINT);
    expect(req.jsonBody).toEqual({});
  });
});

describe("response parsing", () => {
  let jsonSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    jsonSpy = vi.spyOn(Response.prototype, "json");
  });
  afterEach(() => {
    jsonSpy.mockRestore();
  });

  it("resolves null on 204 without touching the (absent) body", async () => {
    server.use(http.delete(api(ENDPOINT), () => new HttpResponse(null, { status: 204 })));

    await expect(apiRequest(ENDPOINT, { method: "DELETE" })).resolves.toBeNull();
    expect(jsonSpy).not.toHaveBeenCalled();
  });

  it("resolves null on a 200 with content-length: 0", async () => {
    server.use(
      http.get(
        api(ENDPOINT),
        () => new HttpResponse("", { status: 200, headers: { "content-length": "0" } }),
      ),
    );

    await expect(apiRequest(ENDPOINT)).resolves.toBeNull();
  });

  it("parses an application/json body into the resolved value", async () => {
    serve({ id: "1", nested: { n: 2 } });

    await expect(apiRequest(ENDPOINT)).resolves.toEqual({ id: "1", nested: { n: 2 } });
  });

  it("resolves the raw string for a non-JSON content type", async () => {
    server.use(
      http.get(
        api(ENDPOINT),
        () => new HttpResponse("plain words", { headers: { "Content-Type": "text/plain" } }),
      ),
    );

    await expect(apiRequest(ENDPOINT)).resolves.toBe("plain words");
  });

  it("rejects with the raw SyntaxError when a JSON content-type carries a malformed body", async () => {
    // Documents today's behaviour: parse failures are NOT wrapped in ApiError,
    // so a call site's `instanceof ApiError` branch will not see them.
    server.use(
      http.get(
        api(ENDPOINT),
        () => new HttpResponse("{not json", { headers: { "Content-Type": "application/json" } }),
      ),
    );

    await expect(apiRequest(ENDPOINT)).rejects.toBeInstanceOf(SyntaxError);
  });
});

describe("error shaping", () => {
  async function failWith(body: JsonBody, status: number, method = "GET") {
    server.use(
      http[method.toLowerCase() as "get" | "post"](api(ENDPOINT), () =>
        HttpResponse.json(body, { status }),
      ),
    );
    return apiRequest(ENDPOINT, { method }).catch((e: unknown) => e as ApiError);
  }

  it("exposes status and the plain-string detail, with detailData null", async () => {
    const err = (await failWith({ detail: "Bad" }, 400)) as ApiError;

    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(400);
    expect(err.detail).toBe("Bad");
    expect(err.detailData).toBeNull();
  });

  it("keeps a structured detail object reachable on detailData (the whole limit/reauth mechanism depends on it)", async () => {
    const err = (await failWith({ detail: { code: "x", n: 1 } }, 400)) as ApiError;

    expect(err.detailData).toEqual({ code: "x", n: 1 });
    expect(err.detail).toBe(JSON.stringify({ code: "x", n: 1 }));
  });

  it("joins FastAPI's 422 field errors into one human sentence", async () => {
    const err = (await failWith(
      { detail: [{ msg: "a", loc: ["body", "x"] }, { msg: "b" }] },
      422,
    )) as ApiError;

    expect(err.detail).toBe("a; b");
  });

  it("stringifies a 422 array that carries no msg keys instead of blanking it", async () => {
    // Pins today's behaviour: `extractErrorDetail` only joins when at least one
    // entry has `msg`, otherwise the array falls through the object branch and
    // is JSON-stringified. The user sees raw JSON, not "An error occurred".
    const err = (await failWith({ detail: [{ loc: ["body"] }] }, 422)) as ApiError;

    expect(err.detail).toBe('[{"loc":["body"]}]');
    expect(err.detailData).toEqual([{ loc: ["body"] }]);
  });

  it("never surfaces an nginx HTML error page to the user", async () => {
    server.use(http.post(api(ENDPOINT), () => nginxBadGateway()));

    const err = (await apiRequest(ENDPOINT, { method: "POST" }).catch(
      (e: unknown) => e,
    )) as ApiError;

    expect(err.status).toBe(502);
    expect(err.detail).toBe("An error occurred");
  });

  it("builds .message as `METHOD endpoint → status: detail` so product analytics groups by request shape", async () => {
    const err = (await failWith({ detail: "Bad" }, 400, "POST")) as ApiError;

    expect(err.message).toBe("POST /api/foo → 400: Bad");
  });

  it("treats a body with no `detail` key as the detail itself", async () => {
    const err = (await failWith({ error: "nope", code: 7 }, 400)) as ApiError;

    expect(err.detailData).toEqual({ error: "nope", code: 7 });
  });
});
