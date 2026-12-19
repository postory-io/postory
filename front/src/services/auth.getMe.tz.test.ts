/**
 * getMe() piggybacks the browser's zone on /api/auth/me (?tz=), and the
 * backend saves it. An automation-driven browser (navigator.webdriver) must not
 * send it, or a QA session in UTC overwrites the real user's zone.
 */
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getMe } from "@/services/auth";

import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;

function setWebdriver(value: boolean | undefined) {
  Object.defineProperty(navigator, "webdriver", { value, configurable: true });
}

describe("getMe tz hint", () => {
  beforeEach(() => {
    server.use(http.get(api("/api/auth/me"), () => HttpResponse.json(makeUser())));
  });
  afterEach(() => {
    setWebdriver(undefined);
    vi.restoreAllMocks();
  });

  it("sends no tz when the browser is automation-driven", async () => {
    setWebdriver(true);
    const requests = captureRequests();
    await getMe();
    const [me] = await requests.matching("/api/auth/me");
    expect(me.searchParams).not.toHaveProperty("tz");
  });

  it.each([false, undefined])("sends ?tz=<zone> when webdriver is %s", async (value) => {
    setWebdriver(value);
    const requests = captureRequests();
    await getMe();
    const [me] = await requests.matching("/api/auth/me");
    expect(ZONE).toBeTruthy();
    expect(me.searchParams.tz).toBe(ZONE);
  });
});
