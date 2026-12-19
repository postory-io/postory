/**
 * The `?buy-slot=` marker: one codec for Channels, /welcome and
 * the cross-page buy-a-slot CTAs, so the network a slot is for survives a
 * top-up on the payment page or a page hop and its connect drawer opens after the buy.
 */
import { describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";

import { stubLocation } from "@/test/fakes/browser";
import { mockRouter } from "@/test/setup";
import { setAccountSlotHandler, useBuyAccountSlot } from "@/services/accountSlotRequest";
import {
  buySlotPath,
  channelsReturnPath,
  NO_SLOT_RETURN,
  readSlotReturn,
  takeSlotReturn,
} from "./slotReturn";

describe("buySlotPath / channelsReturnPath", () => {
  it("carries the network, and 1 for a bare slot or an unknown network", () => {
    expect(channelsReturnPath("threads")).toBe("/settings/channels?buy-slot=threads");
    expect(channelsReturnPath(null)).toBe("/settings/channels?buy-slot=1");
    expect(channelsReturnPath("myspace")).toBe("/settings/channels?buy-slot=1");
    expect(buySlotPath("/welcome?step=1", "x")).toBe("/welcome?step=1&buy-slot=x");
  });

  it("keeps Instagram's own-login tile, so the bought slot reopens that tile", () => {
    expect(buySlotPath("/welcome", "instagram_standalone")).toBe("/welcome?buy-slot=instagram_standalone");
    expect(readSlotReturn("?buy-slot=instagram_standalone")).toBe("instagram_standalone");
  });
});

describe("readSlotReturn", () => {
  it("reads a network, a bare slot, or no marker", () => {
    expect(readSlotReturn("?buy-slot=linkedin")).toBe("linkedin");
    expect(readSlotReturn("?buy-slot=1")).toBeNull();
    expect(readSlotReturn("?buy-slot=nope")).toBeNull();
    expect(readSlotReturn("?buy-slot=")).toBeNull();
    expect(readSlotReturn("?connect=x")).toBe(NO_SLOT_RETURN);
  });
});

describe("takeSlotReturn", () => {
  it("drops the marker and keeps the rest of the query", () => {
    stubLocation("http://localhost:3000/settings/channels?buy-slot=bluesky&tab=import");
    const replace = vi.spyOn(window.history, "replaceState");
    expect(takeSlotReturn()).toBe("bluesky");
    expect(replace).toHaveBeenCalledWith(window.history.state, "", "/settings/channels?tab=import");
  });

  it("leaves the address bar alone when there is no marker", () => {
    stubLocation("http://localhost:3000/settings/channels");
    const replace = vi.spyOn(window.history, "replaceState");
    expect(takeSlotReturn()).toBe(NO_SLOT_RETURN);
    expect(replace).not.toHaveBeenCalled();
  });
});

describe("useBuyAccountSlot with no Channels page mounted", () => {
  it("routes to Channels with the network in the marker", () => {
    setAccountSlotHandler(null);
    const { result } = renderHook(() => useBuyAccountSlot());
    result.current("x");
    expect(mockRouter.push).toHaveBeenCalledWith("/settings/channels?buy-slot=x");
  });

  it("routes to a bare slot when no network is asked for", () => {
    setAccountSlotHandler(null);
    const { result } = renderHook(() => useBuyAccountSlot());
    result.current();
    expect(mockRouter.push).toHaveBeenCalledWith("/settings/channels?buy-slot=1");
  });
});
