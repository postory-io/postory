/**
 * The remaining context contracts.
 *
 * Two separate contracts live here:
 *
 * 1. **"Which providers are mandatory?"** Four hooks throw a named error when
 *    used outside their provider; `useProcessingSession` deliberately does not,
 *    because it ships a working default value. Getting that wrong either
 *    crashes a page or silently no-ops a feature, and only a test distinguishes
 *    "deliberate default" from "forgotten guard".
 * 2. **Referential stability.** `ProcessingSessionContext` hands out a `Set`
 *    that dozens of sidebar rows read; returning a fresh Set for a no-op update
 *    re-renders all of them on every poll.
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { StrictMode, useEffect, useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { HistoryProvider, useHistory } from "@/contexts/HistoryContext";
import { useMobileSidebar } from "@/contexts/MobileSidebarContext";
import {
  ProcessingSessionProvider,
  useProcessingSession,
} from "@/contexts/ProcessingSessionContext";
import { ReferenceDataProvider } from "@/contexts/ReferenceDataContext";
import { useAuth } from "@/hooks/useAuth";
import { useReferenceData } from "@/hooks/useReferenceData";

import { makeReferenceData } from "@/test/factories/reference";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

/**
 * Every case here mounts a real provider and waits on MSW. Vitest's default 5 s
 * budget is comfortable in isolation but not when the whole FE suite runs in
 * parallel inside the container, so each case gets explicit headroom.
 */
const SLOW = 20_000;
const slowIt = (name: string, fn: () => void | Promise<void>) => it(name, fn, SLOW);

/* ------------------------------------------------------------------ *
 * mandatory vs optional providers
 * ------------------------------------------------------------------ */

describe("context guards", () => {
  const cases: [string, () => unknown, string][] = [
    ["useAuth", useAuth, "useAuth must be used within an AuthProvider"],
    [
      "useReferenceData",
      useReferenceData,
      "useReferenceData must be used within a ReferenceDataProvider",
    ],
    ["useHistory", useHistory, "useHistory must be used within a HistoryProvider"],
    [
      "useMobileSidebar",
      useMobileSidebar,
      "useMobileSidebar must be used within MobileSidebarProvider",
    ],
  ];

  it.each(cases)("%s names its missing provider instead of failing later", (_name, hook, message) => {
    function Bare() {
      hook();
      return null;
    }
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

    expect(() => render(<Bare />)).toThrow(message);

    consoleError.mockRestore();
  }, SLOW);

  slowIt("useProcessingSession works without a provider — its default is intentional", () => {
    function Bare() {
      const ctx = useProcessingSession();
      return <span data-testid="size">{ctx.processingSessionIds.size}</span>;
    }

    render(<Bare />);

    expect(screen.getByTestId("size")).toHaveTextContent("0");
  });

  slowIt("HistoryProvider exposes its open/close toggle to consumers", () => {
    function Probe() {
      const { isOpen, openHistory, closeHistory } = useHistory();
      return (
        <button onClick={isOpen ? closeHistory : openHistory}>{String(isOpen)}</button>
      );
    }

    render(
      <HistoryProvider>
        <Probe />
      </HistoryProvider>,
    );

    const button = screen.getByRole("button");
    expect(button).toHaveTextContent("false");
    act(() => button.click());
    expect(button).toHaveTextContent("true");
  });
});

/* ------------------------------------------------------------------ *
 * reference data
 * ------------------------------------------------------------------ */

describe("ReferenceDataProvider", () => {
  // Read from the fixture, never restated: retiring a product mode changed this
  // number and left three hardcoded "4"s failing for a reason that had nothing
  // to do with the provider under test.
  const MODE_COUNT = String(makeReferenceData().modes.length);

  function Probe() {
    const { data, isLoading, error, refresh } = useReferenceData();
    return (
      <div>
        <span data-testid="loading">{String(isLoading)}</span>
        <span data-testid="error">{error ?? "-"}</span>
        <span data-testid="modes">{data ? data.modes.length : "-"}</span>
        <button onClick={() => void refresh()}>refresh</button>
      </div>
    );
  }

  slowIt("does not fetch the catalogue when a route has no reference-data consumer", async () => {
    const requests = captureRequests();

    render(
      <ReferenceDataProvider>
        <div>Marketing page</div>
      </ReferenceDataProvider>,
    );
    await act(async () => {});

    expect(await requests.count("/api/references")).toBe(0);
  });

  slowIt("A failed catalogue fetch surfaces the error and leaves the dropdowns empty, and refresh() recovers", async () => {
    let fail = true;
    server.use(
      http.get(api("/api/references"), () =>
        fail
          ? HttpResponse.json({ detail: "boom" }, { status: 500 })
          : HttpResponse.json({
              ai_models: [{ id: 1, name: "Gemini", slug: "gemini", description: null, version: null, is_disabled: false, order: 1 }],
              modes: [{ id: 1, name: "Auto", slug: "auto", description: null, order: 1, admin_only: false }],
              post_types: [],
              social_media_platforms: [],
              translations: [],
            }),
      ),
    );

    render(
      <ReferenceDataProvider>
        <Probe />
      </ReferenceDataProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"));
    // Rendering a half-built catalogue would silently drop dropdown options;
    // `data` must stay null so consumers show their loading/empty state.
    expect(screen.getByTestId("modes")).toHaveTextContent("-");
    expect(screen.getByTestId("error")).not.toHaveTextContent("-");
    expect(screen.getByTestId("error").textContent).toContain("500");

    fail = false;
    act(() => screen.getByRole("button", { name: "refresh" }).click());

    await waitFor(() => expect(screen.getByTestId("modes")).toHaveTextContent("1"));
    expect(screen.getByTestId("error")).toHaveTextContent("-");
  });

  slowIt("loads the catalogue when first consumed", async () => {
    const data = makeReferenceData();
    server.use(
      http.get(api("/api/references"), () =>
        HttpResponse.json({
          ai_models: data.aiModels.map((m) => ({ ...m, is_disabled: m.isDisabled })),
          modes: data.modes.map((m) => ({ ...m, admin_only: m.adminOnly })),
          post_types: data.postTypes,
          social_media_platforms: data.socialMediaPlatforms,
          translations: data.translations,
        }),
      ),
    );

    render(
      <ReferenceDataProvider>
        <Probe />
      </ReferenceDataProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("modes")).toHaveTextContent(MODE_COUNT));
    expect(screen.getByTestId("error")).toHaveTextContent("-");
  });

  slowIt("deduplicates simultaneous consumers and React StrictMode effects", async () => {
    const requests = captureRequests();
    const data = makeReferenceData();
    server.use(
      http.get(api("/api/references"), () =>
        HttpResponse.json({
          ai_models: data.aiModels.map((m) => ({ ...m, is_disabled: m.isDisabled })),
          modes: data.modes.map((m) => ({ ...m, admin_only: m.adminOnly })),
          post_types: data.postTypes,
          social_media_platforms: data.socialMediaPlatforms,
          translations: data.translations,
        }),
      ),
    );

    render(
      <StrictMode>
        <ReferenceDataProvider>
          <Probe />
          <Probe />
        </ReferenceDataProvider>
      </StrictMode>,
    );

    await waitFor(() =>
      expect(screen.getAllByTestId("modes")[0]).toHaveTextContent(MODE_COUNT),
    );
    expect(await requests.count("/api/references")).toBe(1);
  });

  slowIt("starts loading when a consumer appears after the provider mounted", async () => {
    const requests = captureRequests();
    const data = makeReferenceData();
    server.use(
      http.get(api("/api/references"), () =>
        HttpResponse.json({
          ai_models: data.aiModels.map((m) => ({ ...m, is_disabled: m.isDisabled })),
          modes: data.modes.map((m) => ({ ...m, admin_only: m.adminOnly })),
          post_types: data.postTypes,
          social_media_platforms: data.socialMediaPlatforms,
          translations: data.translations,
        }),
      ),
    );

    function DeferredConsumer() {
      const [visible, setVisible] = useState(false);
      return (
        <>
          <button onClick={() => setVisible(true)}>show consumer</button>
          {visible ? <Probe /> : null}
        </>
      );
    }

    render(
      <ReferenceDataProvider>
        <DeferredConsumer />
      </ReferenceDataProvider>,
    );

    expect(await requests.count("/api/references")).toBe(0);
    act(() => screen.getByRole("button", { name: "show consumer" }).click());

    await waitFor(() => expect(screen.getByTestId("modes")).toHaveTextContent(MODE_COUNT));
    expect(await requests.count("/api/references")).toBe(1);
  });
});

/* ------------------------------------------------------------------ *
 * processing sessions
 * ------------------------------------------------------------------ */

describe("ProcessingSessionContext", () => {
  const seen: Set<string>[] = [];
  let ctx!: ReturnType<typeof useProcessingSession>;

  function Probe() {
    const value = useProcessingSession();
    // `seen` records the Set identity handed out on EVERY render — that is the
    // whole subject here. The action handles are captured in an effect instead,
    // because assigning a module variable during render is an impurity.
    seen.push(value.processingSessionIds);
    useEffect(() => {
      ctx = value;
    }, [value]);
    return <span data-testid="ids">{[...value.processingSessionIds].join(",") || "-"}</span>;
  }

  function mount() {
    seen.length = 0;
    return render(
      <ProcessingSessionProvider>
        <Probe />
      </ProcessingSessionProvider>,
    );
  }

  slowIt("Adding an id that is already processing keeps the same Set — no re-render storm", () => {
    mount();

    act(() => ctx.addProcessingSession("s1"));
    const afterFirst = seen.at(-1)!;
    act(() => ctx.addProcessingSession("s1"));

    expect(screen.getByTestId("ids")).toHaveTextContent("s1");
    // Identity, not equality: every sidebar row memoises on this reference.
    expect(seen.at(-1)).toBe(afterFirst);
  });

  slowIt("re-sending the same members in a different order keeps the same Set", () => {
    mount();

    act(() => ctx.setProcessingSessions(["s1", "s2"]));
    const afterFirst = seen.at(-1)!;
    // The poll response order is not stable; treating it as a change would
    // re-render the whole sidebar every few seconds.
    act(() => ctx.setProcessingSessions(["s2", "s1"]));

    expect(seen.at(-1)).toBe(afterFirst);
  });

  slowIt("removing an id that is not present keeps the same Set", () => {
    mount();

    act(() => ctx.addProcessingSession("s1"));
    const afterAdd = seen.at(-1)!;
    act(() => ctx.removeProcessingSession("nope"));

    expect(seen.at(-1)).toBe(afterAdd);
  });

  slowIt("a genuine change produces a new Set", () => {
    mount();

    act(() => ctx.addProcessingSession("s1"));
    const afterAdd = seen.at(-1)!;
    act(() => ctx.addProcessingSession("s2"));

    expect(seen.at(-1)).not.toBe(afterAdd);
    expect(screen.getByTestId("ids")).toHaveTextContent("s1,s2");
  });
});
