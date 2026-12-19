import { beforeEach, describe, expect, it, vi } from "vitest";
import { http, HttpResponse } from "msw";
import { renderWith } from "@/test/render/providers";
import { screen, userEvent, waitFor } from "@/test/render";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { api } from "@/test/msw/base";
import { OllamaSettings } from "./OllamaSettings";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const BASE = "http://host.docker.internal:11434";
const model = (name: string, tools: boolean | null, fits = true) => ({
  name, size: 9_300_000_000, family: "qwen3", parameters: "14.8B", capabilities: tools ? ["completion", "tools"] : ["completion"],
  tools, vision: false, context_length: 40960, fits,
});
let saved = { base_url: BASE, has_key: false, models: [] as string[], missing: [] as string[], state: null as string | null, default_base_url: BASE };

beforeEach(() => {
  saved = { base_url: BASE, has_key: false, models: [], missing: [], state: null, default_base_url: BASE };
  server.use(
    http.get(api("/api/local-ai/ollama"), () => HttpResponse.json(saved)),
    http.post(api("/api/local-ai/ollama/models"), () => HttpResponse.json({ models: [
      model("qwen3:14b", true), model("gemma3:4b", false), model("old:1b", null),
    ] })),
    http.put(api("/api/local-ai/ollama"), async ({ request }) => {
      const body = await request.json() as { base_url: string; models: string[] };
      saved = { ...saved, base_url: body.base_url, models: body.models, state: "ready" };
      return HttpResponse.json(saved);
    }),
  );
});

describe("Ollama settings", () => {
  it("reads the server's models, offers only the ones that can run the agent, and saves the choice", async () => {
    const requests = captureRequests();
    renderWith(<OllamaSettings />);
    await userEvent.click(await screen.findByRole("button", { name: "Check server" }));
    const qwen = await screen.findByRole("checkbox", { name: /qwen3:14b/ });
    expect(screen.getByRole("checkbox", { name: /gemma3:4b/ })).toBeDisabled();
    expect(screen.getByText("No tool support: can't run the Postory Agent")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /old:1b/ })).toBeEnabled(); // the server does not say: allowed
    await userEvent.click(qwen);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(async () => expect((await requests.matching("/api/local-ai/ollama")).filter((r) => r.method === "PUT")
      .map((r) => r.jsonBody)).toEqual([{ base_url: BASE, models: ["qwen3:14b"] }]));
  });

  it("says why a server cannot be read", async () => {
    server.use(http.post(api("/api/local-ai/ollama/models"), () =>
      HttpResponse.json({ detail: "Your Ollama server isn't answering.", code: "ollama_unavailable" }, { status: 409 })));
    renderWith(<OllamaSettings />);
    await userEvent.click(await screen.findByRole("button", { name: "Check server" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Ollama isn't answering at this address.");
  });

  it("names a model the server refused, and drops one the server no longer has on saving", async () => {
    saved = { ...saved, models: ["gone:7b", "qwen3:14b"], missing: ["gone:7b"], state: "ready" };
    const requests = captureRequests();
    renderWith(<OllamaSettings />);
    expect(await screen.findByText("No longer on the server: gone:7b")).toBeInTheDocument();
    await screen.findByRole("checkbox", { name: /qwen3:14b/ });
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(async () => expect((await requests.matching("/api/local-ai/ollama")).filter((r) => r.method === "PUT")
      .map((r) => r.jsonBody)).toEqual([{ base_url: BASE, models: ["qwen3:14b"] }]));
    server.use(http.put(api("/api/local-ai/ollama"), () => HttpResponse.json(
      { detail: "x", code: "ollama_model_no_tools", model: "old:1b" }, { status: 422 })));
    await userEvent.click(screen.getByRole("checkbox", { name: /old:1b/ }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("old:1b can't call tools, so it can't run the Postory Agent.");
  });

  it("drops on saving a chosen model the server now says has no tools, whose box can no longer be unticked", async () => {
    saved = { ...saved, models: ["gemma3:4b", "qwen3:14b"], state: "ready" };
    const requests = captureRequests();
    renderWith(<OllamaSettings />);
    expect(await screen.findByRole("checkbox", { name: /gemma3:4b/ })).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /old:1b/ }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(async () => expect((await requests.matching("/api/local-ai/ollama")).filter((r) => r.method === "PUT")
      .map((r) => r.jsonBody)).toEqual([{ base_url: BASE, models: ["qwen3:14b", "old:1b"] }]));
  });

  it("keeps a choice the list read from another address would drop", async () => {
    saved = { ...saved, models: ["gemma3:4b"], state: "ready" };
    const requests = captureRequests();
    renderWith(<OllamaSettings />);
    expect(await screen.findByRole("checkbox", { name: /gemma3:4b/ })).toBeDisabled();
    const field = screen.getByLabelText("Server address");
    await userEvent.clear(field);
    await userEvent.type(field, "http://gpu-box:11434");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(async () => expect((await requests.matching("/api/local-ai/ollama")).filter((r) => r.method === "PUT")
      .map((r) => r.jsonBody)).toEqual([{ base_url: "http://gpu-box:11434", models: ["gemma3:4b"] }]));
  });

  it("says a key is set on the server and never asks for one", async () => {
    saved = { ...saved, has_key: true };
    renderWith(<OllamaSettings />);
    expect(await screen.findByText("API key: set on the server (OLLAMA_API_KEY)")).toBeInTheDocument();
    expect(screen.queryByLabelText(/key/i)).toBeNull();
  });
});
