/**
 * The catalogue's quiet reload for a model menu on open: with model
 * sections it re-reads with no loading state, so a login done meanwhile shows; without
 * them it sends nothing.
 */
import { act, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { ReferenceDataProvider } from "@/contexts/ReferenceDataContext";
import { useReferenceData } from "@/hooks/useReferenceData";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";

const SLOW = 20_000;

const base = {
  ai_models: [{ id: 1, name: "Gemini", slug: "gemini", description: null, version: null, is_disabled: false, order: 1, section: null }],
  modes: [{ id: 1, name: "Auto", slug: "auto", description: null, order: 1, admin_only: false }],
  post_types: [],
  social_media_platforms: [],
  translations: [],
  default_model_slug: "gemini",
};
const withClaude = (state: string) => ({
  ...base,
  ai_models: [...base.ai_models, { id: -1, name: "Claude", slug: "claude-subscription", description: null, version: null, is_disabled: false, order: 100, section: "claude" }],
  model_sections: [{
    key: "claude", title: "Claude subscription", state,
    message: state === "ready" ? null : "Not logged in.", resets_at: null,
  }],
});

// Each render's isLoading; its length counts the renders.
let loadingSeen: boolean[] = [];
// Quiet reads finished, counted outside React so counting re-renders nothing.
let reloadsDone = 0;
function Probe() {
  const { data, isLoading, reloadQuietly } = useReferenceData();
  loadingSeen.push(isLoading);
  return (
    <div>
      <span data-testid="state">{data ? data.modelSections?.[0]?.state ?? "none" : "-"}</span>
      <button onClick={() => void reloadQuietly().then(() => { reloadsDone += 1; })}>open menu</button>
    </div>
  );
}

function serveSequence(bodies: unknown[]) {
  let i = 0;
  server.use(http.get(api("/api/references"), () => {
    const body = bodies[Math.min(i, bodies.length - 1)];
    i += 1;
    return body === "fail" ? HttpResponse.json({ detail: "boom" }, { status: 500 }) : HttpResponse.json(body as object);
  }));
}

async function openMenu() {
  const target = reloadsDone + 1;
  await act(async () => screen.getByText("open menu").click());
  await waitFor(() => expect(reloadsDone).toBe(target));
}

async function mountLoaded() {
  loadingSeen = [];
  render(<ReferenceDataProvider><Probe /></ReferenceDataProvider>);
  await waitFor(() => expect(screen.getByTestId("state")).not.toHaveTextContent("-"));
  loadingSeen = [];
}

describe("ReferenceDataProvider reloadQuietly", () => {
  it("with sections re-reads with no loading state, and a login done meanwhile shows", async () => {
    serveSequence([withClaude("logged_out"), withClaude("ready")]);
    const requests = captureRequests();
    await mountLoaded();
    expect(screen.getByTestId("state")).toHaveTextContent("logged_out");

    await openMenu();

    expect(screen.getByTestId("state")).toHaveTextContent("ready");
    expect(loadingSeen).not.toContain(true);
    expect(await requests.count("/api/references")).toBe(2);
  }, SLOW);

  it("without sections sends nothing", async () => {
    serveSequence([base]);
    const requests = captureRequests();
    await mountLoaded();
    expect(screen.getByTestId("state")).toHaveTextContent("none");

    await openMenu();

    expect(await requests.count("/api/references")).toBe(1);
  }, SLOW);

  it("a failed read keeps the state shown; an unchanged one re-renders nothing", async () => {
    serveSequence([withClaude("logged_out"), "fail", withClaude("logged_out")]);
    await mountLoaded();

    await openMenu();
    expect(screen.getByTestId("state")).toHaveTextContent("logged_out");

    const before = loadingSeen.length;
    await openMenu();
    expect(screen.getByTestId("state")).toHaveTextContent("logged_out");
    expect(loadingSeen.length).toBe(before);
    expect(loadingSeen).not.toContain(true);
  }, SLOW);
});
