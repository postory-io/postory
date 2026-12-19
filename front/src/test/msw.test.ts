/**
 * Guards on the MSW layer.
 *
 * The whole suite's isolation rests on three properties: handler URLs match the
 * API client's base URL, `server.use()` overrides win, and the request recorder
 * sees the real request. If any of them silently broke, twelve suites would go
 * green while testing nothing. The usage snapshot, plans and blog: cloud/test/msw.test.ts.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { apiRequest, ApiError } from "@/services/api";

import { API_BASE, api } from "./msw/base";
import { captureRequests, sequence } from "./msw/record";
import { server } from "./msw/server";
import { nginxBadGateway } from "./factories/errors";

describe("base url", () => {
  it("is computed with the SAME expression as services/api.ts", () => {
    // A drift here shows up as an "unhandled request" error that points at the
    // component instead of at the config, so it is worth pinning.
    expect(API_BASE).toBe(process.env.NEXT_PUBLIC_API_URL || "http://localhost:5551");
    expect(api("/api/usage/me")).toBe(`${API_BASE}/api/usage/me`);
  });
});

describe("error factories through the real api client", () => {
  it("serves nginx's HTML 502, not a JSON body", async () => {
    server.use(http.get(api("/api/posts"), () => nginxBadGateway()));
    const err = await apiRequest("/api/posts", { skipAuth: true }).catch((e) => e);
    expect((err as ApiError).status).toBe(502);
  });
});

describe("captureRequests", () => {
  it("records method, path, search params and parsed body of the real request", async () => {
    const requests = captureRequests();
    server.use(http.post(api("/api/posts"), () => HttpResponse.json({ ok: true })));
    await apiRequest("/api/posts?draft=1", { method: "POST", body: { content: "hi" } });

    const [record] = await requests.matching("/api/posts");
    expect(record.method).toBe("POST");
    expect(record.path).toBe("/api/posts");
    expect(record.searchParams).toEqual({ draft: "1" });
    expect(record.jsonBody).toEqual({ content: "hi" });
  });
});

describe("sequence", () => {
  it("returns each value in turn then repeats the last, for poll tests", () => {
    const next = sequence("pending", "running", "completed");
    expect([next(), next(), next(), next()]).toEqual([
      "pending",
      "running",
      "completed",
      "completed",
    ]);
  });
});
