/**
 * `serverApiFetch`'s one replay.
 *
 * The question every case asks is "how many times did the backend actually see
 * this request?" — a connect-refused GET must be replayed exactly once, and
 * nothing else may be replayed at all.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { isConnectRefused, serverApiFetch } from "./serverApiFetch";

/** What undici throws when the TCP connect is refused: a `TypeError: fetch
 *  failed` wrapping the syscall error in `cause`. */
function connectRefused(): TypeError {
  const cause = Object.assign(new Error("connect ECONNREFUSED 172.18.0.7:5551"), {
    code: "ECONNREFUSED",
    syscall: "connect",
  });
  return new TypeError("fetch failed", { cause });
}

/** The same failure when the `back` alias resolved to several addresses: an
 *  AggregateError of per-address errors. */
function connectRefusedAggregate(): TypeError {
  const inner = [
    Object.assign(new Error("connect ECONNREFUSED 172.18.0.7:5551"), { code: "ECONNREFUSED" }),
    Object.assign(new Error("connect ECONNREFUSED 172.18.0.9:5551"), { code: "ECONNREFUSED" }),
  ];
  return new TypeError("fetch failed", { cause: new AggregateError(inner, "") });
}

function stubFetch(...steps: (Response | Error)[]) {
  const calls: string[] = [];
  const fn = vi.fn((url: string) => {
    calls.push(url);
    const step = steps[calls.length - 1] ?? steps[steps.length - 1];
    return step instanceof Error ? Promise.reject(step) : Promise.resolve(step);
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const URL_UNDER_TEST = "http://back:5551/api/plans";

describe("serverApiFetch — the deploy-window connect refusal", () => {
  it("replays a refused GET once and returns the second response", async () => {
    const calls = stubFetch(connectRefused(), new Response("{}", { status: 200 }));

    const res = await serverApiFetch(URL_UNDER_TEST);

    expect(res.status).toBe(200);
    expect(calls).toEqual([URL_UNDER_TEST, URL_UNDER_TEST]);
  });

  it("replays the AggregateError form too — the multi-A-record shape", async () => {
    const calls = stubFetch(connectRefusedAggregate(), new Response("{}", { status: 200 }));

    await expect(serverApiFetch(URL_UNDER_TEST)).resolves.toBeInstanceOf(Response);
    expect(calls).toHaveLength(2);
  });

  it("propagates a second refusal instead of looping", async () => {
    const calls = stubFetch(connectRefused(), connectRefused(), new Response("{}"));

    await expect(serverApiFetch(URL_UNDER_TEST)).rejects.toThrow("fetch failed");
    expect(calls).toHaveLength(2);
  });

  it("does not replay a write — a refused POST is rethrown untouched", async () => {
    const calls = stubFetch(connectRefused(), new Response("{}", { status: 200 }));

    await expect(
      serverApiFetch(URL_UNDER_TEST, { method: "POST", body: "{}" })
    ).rejects.toThrow("fetch failed");
    expect(calls).toHaveLength(1);
  });

  it("does not replay a socket that died after the request was written", async () => {
    // UND_ERR_SOCKET means the backend may have processed the request, so a
    // replay could spend a second metered unit. Deliberately out of scope.
    const socketDied = new TypeError("fetch failed", {
      cause: Object.assign(new Error("other side closed"), { code: "UND_ERR_SOCKET" }),
    });
    const calls = stubFetch(socketDied, new Response("{}", { status: 200 }));

    await expect(serverApiFetch(URL_UNDER_TEST)).rejects.toThrow("fetch failed");
    expect(calls).toHaveLength(1);
  });

  it("passes an HTTP error status straight through — no status-code retry here", async () => {
    const calls = stubFetch(new Response("bad gateway", { status: 502 }));

    const res = await serverApiFetch(URL_UNDER_TEST);

    expect(res.status).toBe(502);
    expect(calls).toHaveLength(1);
  });
});

describe("isConnectRefused", () => {
  it("finds the code through a nested cause chain", () => {
    const wrapped = new Error("outer", { cause: connectRefused() });
    expect(isConnectRefused(wrapped)).toBe(true);
  });

  it("is false for anything that is not a refused connect", () => {
    expect(isConnectRefused(new Error("boom"))).toBe(false);
    expect(isConnectRefused(undefined)).toBe(false);
    expect(isConnectRefused({ code: "ETIMEDOUT" })).toBe(false);
  });

  it("terminates on a self-referential cause chain", () => {
    const loop = new Error("loop") as Error & { cause?: unknown };
    loop.cause = loop;
    expect(isConnectRefused(loop)).toBe(false);
  });
});
