/**
 * The reference data's first read failed: with none the chat has no message box, so it is read
 * again when the page or the connection is back, when something new needs it, and by the box's
 * own Try again — never once per consumer.
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatInput } from "@/components/chat/ChatInput";
import { FAILED_READ_GAP_MS, ReferenceDataContext, ReferenceDataProvider } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import { useReferenceData } from "@/hooks/useReferenceData";
import { renderWithProviders } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

const SLOW = 20_000;
const BODY = {
  ai_models: [{ id: 1, name: "Gemini", slug: "gemini", description: null, version: null, is_disabled: false, order: 1, section: null }],
  modes: [], post_types: [], social_media_platforms: [], translations: [], default_model_slug: "gemini",
};

let up = false;
let ahead = 0;
beforeEach(() => {
  up = false;
  ahead = 0;
  const now = Date.now.bind(Date);
  vi.spyOn(Date, "now").mockImplementation(() => now() + ahead);
  server.use(http.get(api("/api/references"), () =>
    up ? HttpResponse.json(BODY) : HttpResponse.json({ detail: "boom" }, { status: 500 })));
});
afterEach(() => { vi.restoreAllMocks(); });

function Probe({ id }: { id: string }) {
  const { data, isLoading, error } = useReferenceData();
  return <span data-testid={id}>{data ? "loaded" : isLoading ? "loading" : error ? "failed" : "-"}</span>;
}
const page = (...ids: string[]) => <ReferenceDataProvider>{ids.map((id) => <Probe key={id} id={id} />)}</ReferenceDataProvider>;

describe("a first read of the reference data that failed", () => {
  it("is read again when the window is back, and the page has its data", async () => {
    render(page("a"));
    await waitFor(() => expect(screen.getByTestId("a")).toHaveTextContent("failed"));

    up = true;
    ahead = FAILED_READ_GAP_MS;
    // The page listens from an effect that runs after "failed" is drawn; on a loaded Mac one event
    // sent at once came before it, and the next read is FAILED_READ_RETRY_MS away.
    await waitFor(() => {
      act(() => { window.dispatchEvent(new Event("focus")); });
      expect(screen.getByTestId("a")).toHaveTextContent("loaded");
    });
  }, SLOW);

  it("is read again by a consumer that mounts later, once for all that do", async () => {
    const requests = captureRequests();
    const { rerender } = render(page("a"));
    await waitFor(() => expect(screen.getByTestId("a")).toHaveTextContent("failed"));

    // Straight after the failure: no storm.
    rerender(page("a", "b", "c"));
    expect(screen.getByTestId("c")).toHaveTextContent("failed");
    expect(await requests.count("/api/references")).toBe(1);

    up = true;
    ahead = FAILED_READ_GAP_MS;
    rerender(page("a", "b", "c", "d", "e"));
    await waitFor(() => expect(screen.getByTestId("a")).toHaveTextContent("loaded"));
    expect(await requests.count("/api/references")).toBe(2);
  }, SLOW);

  it("asks nothing on a page where nothing needs it", async () => {
    const requests = captureRequests();
    render(page());
    act(() => { window.dispatchEvent(new Event("focus")); });
    expect(await requests.count("/api/references")).toBe(0);
  }, SLOW);
});

describe("the message box with no reference data", () => {
  function Composer() {
    return <ChatInput {...useChatInputState({ scope: "posts" })} simple onSubmit={vi.fn()} />;
  }

  it("says it did not load and Try again reads the data again; while it loads it says nothing", async () => {
    const refresh = vi.fn(async () => {});
    const { unmount } = renderWithProviders(
      <ReferenceDataContext.Provider value={makeReferenceValue({ data: null, isLoading: false, error: "boom", refresh })}><Composer /></ReferenceDataContext.Provider>,
    );
    expect(screen.getByTestId("chat-composer-failed")).toHaveTextContent("Couldn't load the message box.");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refresh).toHaveBeenCalledOnce();
    unmount();

    renderWithProviders(
      <ReferenceDataContext.Provider value={makeReferenceValue({ data: null, isLoading: true })}><Composer /></ReferenceDataContext.Provider>,
    );
    expect(screen.queryByTestId("chat-composer-failed")).not.toBeInTheDocument();
  }, SLOW);
});
