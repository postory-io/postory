import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  CONNECTORS_CHANGED_EVENT,
  connectBluesky,
  connectLinkedIn,
  connectThreads,
  connectTikTok,
  connectX,
  disconnectConnection,
} from "./connectors";

const apiRequest = vi.hoisted(() => vi.fn());
vi.mock("./api", () => ({ apiRequest }));

// A list held open (the header's "needs attention" chip, the composer's channels) reads again on this event:
// a call that changes the channels and stays silent leaves it stale until a reload.
describe("a change to the user's channels is announced", () => {
  const heard = vi.fn();
  beforeEach(() => window.addEventListener(CONNECTORS_CHANGED_EVENT, heard));
  afterEach(() => {
    window.removeEventListener(CONNECTORS_CHANGED_EVENT, heard);
    heard.mockReset();
    apiRequest.mockReset();
  });

  const calls: [string, () => Promise<unknown>][] = [
    ["connectX", () => connectX("code", "state")],
    ["connectThreads", () => connectThreads("code", "state")],
    ["connectLinkedIn", () => connectLinkedIn("code", "state")],
    ["connectBluesky", () => connectBluesky("code", "state")],
    ["connectTikTok", () => connectTikTok("code", "state")],
    ["disconnectConnection", () => disconnectConnection("c1")],
  ];

  it.each(calls)("%s, once it went through", async (_name, call) => {
    apiRequest.mockResolvedValue({ id: "c1" });
    await call();
    expect(heard).toHaveBeenCalledTimes(1);
  });

  it.each(calls)("%s says nothing when refused", async (_name, call) => {
    apiRequest.mockRejectedValue(new Error("refused"));
    await expect(call()).rejects.toThrow("refused");
    expect(heard).not.toHaveBeenCalled();
  });
});
