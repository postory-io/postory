import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  claimOAuthCallback,
  isTrustedOAuthOrigin,
  listenForOAuthCallback,
  oauthPeerOrigins,
  type OAuthCallbackBroadcast,
} from "./oauthConnectChannel";

/** An in-memory BroadcastChannel: delivers to every other open instance of the
 *  same name, asynchronously, like the real one. */
class FakeChannel {
  static open = new Set<FakeChannel>();
  private listeners = new Set<(event: MessageEvent) => void>();
  constructor(readonly name: string) {
    FakeChannel.open.add(this);
  }
  addEventListener(_: "message", fn: (event: MessageEvent) => void) {
    this.listeners.add(fn);
  }
  removeEventListener(_: "message", fn: (event: MessageEvent) => void) {
    this.listeners.delete(fn);
  }
  postMessage(data: unknown) {
    const copy = structuredClone(data);
    for (const peer of FakeChannel.open) {
      if (peer === this || peer.name !== this.name) continue;
      queueMicrotask(() => peer.listeners.forEach((fn) => fn({ data: copy } as MessageEvent)));
    }
  }
  close() {
    FakeChannel.open.delete(this);
  }
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const TYPE = "x_oauth_callback";

/** A popup-side channel that records what the opener answers. */
function popupSide() {
  const channel = new FakeChannel("postory-oauth-connect");
  const heard: unknown[] = [];
  channel.addEventListener("message", (event) => heard.push(event.data));
  return { channel, heard };
}

beforeEach(() => {
  FakeChannel.open.clear();
  vi.stubGlobal("BroadcastChannel", FakeChannel);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("listenForOAuthCallback", () => {
  it("claims and hands over a fresh callback", async () => {
    const onCallback = vi.fn();
    const stop = listenForOAuthCallback(TYPE, onCallback, () => true);
    const { channel, heard } = popupSide();

    channel.postMessage({ kind: "callback", type: TYPE, nonce: "n1", code: "c", sent_at: Date.now() });
    await flush();

    expect(heard).toEqual([{ kind: "claim", type: TYPE, nonce: "n1" }]);
    expect(onCallback).toHaveBeenCalledTimes(1);
    stop();
  });

  it("leaves a callback delivered after the popup stopped waiting, and still settles on done", async () => {
    // A backgrounded opener woke 3 min later and got the queued callback;
    // claiming it re-spent a code the popup had already exchanged.
    const onCallback = vi.fn();
    const onDone = vi.fn();
    const stop = listenForOAuthCallback(TYPE, onCallback, () => true, onDone);
    const { channel, heard } = popupSide();

    channel.postMessage({ kind: "callback", type: TYPE, nonce: "n1", code: "c", sent_at: Date.now() - 5_000 });
    channel.postMessage({ kind: "done", type: TYPE, nonce: "n1" });
    await flush();

    expect(heard).toEqual([]);
    expect(onCallback).not.toHaveBeenCalled();
    expect(onDone).toHaveBeenCalledWith({ kind: "done", type: TYPE, nonce: "n1" });
    stop();
  });

  it("keeps claiming a callback without sent_at (a popup on an older build)", async () => {
    const onCallback = vi.fn();
    const stop = listenForOAuthCallback(TYPE, onCallback, () => true);
    const { channel } = popupSide();

    channel.postMessage({ kind: "callback", type: TYPE, nonce: "n1", code: "c" });
    await flush();

    expect(onCallback).toHaveBeenCalledTimes(1);
    stop();
  });
});

describe("claimOAuthCallback", () => {
  it("stamps the broadcast with its send time", async () => {
    const opener = new FakeChannel("postory-oauth-connect");
    const heard: OAuthCallbackBroadcast[] = [];
    opener.addEventListener("message", (event) => {
      heard.push(event.data);
      opener.postMessage({ kind: "claim", type: TYPE, nonce: event.data.nonce });
    });
    const before = Date.now();

    const claimed = await claimOAuthCallback({ kind: "callback", type: TYPE, nonce: "n1", code: "c" });

    expect(claimed).toBe(true);
    expect(heard).toHaveLength(1);
    expect(heard[0].sent_at).toBeGreaterThanOrEqual(before);
    expect(heard[0].sent_at).toBeLessThanOrEqual(Date.now());
  });
});

describe("oauthPeerOrigins", () => {
  const at = (href: string) => vi.stubGlobal("window", { location: new URL(href) });

  it("is the live site alone on the live site", () => {
    at("https://postory.io/accounts");
    expect(oauthPeerOrigins()).toEqual(["https://postory.io"]);
    expect(isTrustedOAuthOrigin("https://localhost")).toBe(false);
    expect(isTrustedOAuthOrigin("https://127.0.0.1")).toBe(false);
  });

  it.each(["http://localhost:5570/a", "http://127.0.0.1:5570/a"])("joins both loopback names on %s", (href) => {
    at(href);
    expect(isTrustedOAuthOrigin("http://localhost:5570")).toBe(true);
    expect(isTrustedOAuthOrigin("http://127.0.0.1:5570")).toBe(true);
    expect(isTrustedOAuthOrigin("http://localhost:9999")).toBe(false);
  });
});
