/**
 * AI instructions keep what the user typed and stay within the
 * server's cap (S-cap).
 *
 * The defect: the form saved only on its Save button, so text typed and left by
 * a click on another Settings section was gone, with no warning. Each section
 * now saves on its textarea's blur, on its switch, and when the form unmounts
 * with an edit still unsaved; the Save button stays. The cap (2,000) stops the
 * textarea and shows a counter near it; a longer value stored before the cap
 * still loads and is edited down.
 */
import { http, HttpResponse } from "msw";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { renderWithAuth } from "@/test/render/auth";
import { screen, waitFor } from "@/test/render";
import type { AgentPreferences } from "@/types/creator-settings";

import { AIInstructionsSettings } from "./AIInstructionsSettings";
import { MAX_INSTRUCTIONS_CHARS } from "./useInstructionsAutosave";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const URL = api("/api/creator-settings");

function prefs(over: Partial<AgentPreferences> = {}): AgentPreferences {
  return {
    assistant_preferences: { content: "", enabled: true },
    writer_preferences: { content: "be brief", enabled: true },
    ...over,
  };
}

/** GET answers `stored`; PUT echoes what it was sent, or `putResponse` when given. */
function serve(stored: AgentPreferences, putResponse?: () => Response) {
  server.use(
    http.get(URL, () => HttpResponse.json({ agent_preferences: stored })),
    http.put(URL, async ({ request }) =>
      putResponse ? putResponse() : HttpResponse.json(await request.json()),
    ),
  );
}

async function puts(requests: ReturnType<typeof captureRequests>) {
  const all = await requests.matching("/api/creator-settings");
  return all.filter((r) => r.method === "PUT").map((r) => (r.jsonBody as { agent_preferences: AgentPreferences }).agent_preferences);
}

async function renderLoaded() {
  const view = renderWithAuth(<AIInstructionsSettings />);
  const [assistant, writer] = await screen.findAllByRole("textbox");
  return { ...view, assistant, writer };
}

describe("AI instructions save without the Save button (S3)", () => {
  it("text typed and left (a click elsewhere) is saved, quietly", async () => {
    serve(prefs({ local_subscriptions: { claude: false, codex: true } }));
    const requests = captureRequests();
    const user = userEvent.setup();
    const { writer } = await renderLoaded();

    await user.type(writer, ". end every post with #test");
    expect(await puts(requests)).toHaveLength(0);
    await user.click(document.body);

    await waitFor(async () => expect(await puts(requests)).toHaveLength(1));
    const [sent] = await puts(requests);
    expect(sent.writer_preferences).toEqual({ content: "be brief. end every post with #test", enabled: true });
    expect(Object.keys(sent)).toEqual(["writer_preferences"]);
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    const { toast } = await import("sonner");
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("a blur with nothing changed sends nothing", async () => {
    serve(prefs());
    const requests = captureRequests();
    const user = userEvent.setup();
    const { writer } = await renderLoaded();

    await user.click(writer);
    await user.click(document.body);

    expect(await puts(requests)).toHaveLength(0);
  });

  it("the switch saves its section at once", async () => {
    serve(prefs());
    const requests = captureRequests();
    const user = userEvent.setup();
    await renderLoaded();

    await user.click(screen.getAllByRole("switch")[1]);

    await waitFor(async () => expect(await puts(requests)).toHaveLength(1));
    const [sent] = await puts(requests);
    expect(sent.writer_preferences).toEqual({ content: "be brief", enabled: false });
  });

  it("leaving the section with an edit still focused saves it", async () => {
    serve(prefs());
    const requests = captureRequests();
    const user = userEvent.setup();
    const { assistant, unmount } = await renderLoaded();

    await user.type(assistant, "Call me Sam");
    unmount();

    await waitFor(async () => expect(await puts(requests)).toHaveLength(1));
    const [sent] = await puts(requests);
    expect(sent.assistant_preferences.content).toBe("Call me Sam");
  });

  it("a failed save keeps the text, says so, and is retried only by Save", async () => {
    serve(prefs(), () => HttpResponse.json({ detail: "boom" }, { status: 500 }));
    const requests = captureRequests();
    const user = userEvent.setup();
    const { writer, unmount } = await renderLoaded();

    await user.type(writer, "!");
    await user.click(document.body);

    expect(
      await screen.findByText("Not saved. Your text is still here; press Save to try again."),
    ).toBeInTheDocument();
    expect(writer).toHaveValue("be brief!");
    const { toast } = await import("sonner");
    expect(toast.error).toHaveBeenCalledWith("Failed to save settings");

    await user.click(writer);
    await user.click(document.body);
    expect(await puts(requests)).toHaveLength(1);
    await user.click(screen.getAllByRole("button", { name: "Save" })[1]);
    await waitFor(async () => expect(await puts(requests)).toHaveLength(2));
    unmount();
    expect(await puts(requests)).toHaveLength(2);
  });

  it("Save clicked from the focused textarea sends one PUT: the blur's, which Save waits for", async () => {
    let answer: (() => void) | undefined;
    server.use(
      http.get(URL, () => HttpResponse.json({ agent_preferences: prefs() })),
      http.put(URL, async ({ request }) => {
        const body = await request.json();
        await new Promise<void>((resolve) => { answer = resolve; });
        return HttpResponse.json(body);
      }),
    );
    const requests = captureRequests();
    const user = userEvent.setup();
    const { writer } = await renderLoaded();

    await user.type(writer, "!");
    await user.click(screen.getAllByRole("button", { name: "Save" })[1]);
    await waitFor(() => expect(answer).toBeDefined());
    answer?.();

    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(await puts(requests)).toHaveLength(1);
    // Save again with nothing changed: the server holds it, nothing goes.
    await user.click(screen.getAllByRole("button", { name: "Save" })[1]);
    expect(await puts(requests)).toHaveLength(1);
  });
});

describe("AI instructions cap (S-cap)", () => {
  it("the textarea stops at the cap and counts near it", async () => {
    serve(prefs({ writer_preferences: { content: "a".repeat(1700), enabled: true } }));
    const { assistant, writer } = await renderLoaded();

    expect(writer).toHaveAttribute("maxLength", String(MAX_INSTRUCTIONS_CHARS));
    expect(assistant).toHaveAttribute("maxLength", String(MAX_INSTRUCTIONS_CHARS));
    // Only the section near the cap shows a counter.
    expect(screen.getAllByTestId("instructions-counter")).toHaveLength(1);
    expect(screen.getByTestId("instructions-counter")).toHaveTextContent(/^1,700 \/ 2,000$/);
  });

  it("a value stored over the cap loads, is refused locally, and saves once shortened", async () => {
    const long = "x".repeat(MAX_INSTRUCTIONS_CHARS + 5);
    serve(prefs({ writer_preferences: { content: long, enabled: true } }));
    const requests = captureRequests();
    const user = userEvent.setup();
    const { writer } = await renderLoaded();

    expect(writer).toHaveValue(long);
    expect(screen.getByTestId("instructions-counter")).toHaveTextContent(/^2,005 \/ 2,000$/);
    await user.click(screen.getAllByRole("button", { name: "Save" })[1]);
    expect(await screen.findByText("Not saved: keep it to 2,000 characters.")).toBeInTheDocument();
    expect(await puts(requests)).toHaveLength(0);

    await user.click(writer);
    await user.keyboard("{End}{Backspace>5/}");
    await user.click(document.body);
    await waitFor(async () => expect(await puts(requests)).toHaveLength(1));
    expect((await puts(requests))[0].writer_preferences.content).toHaveLength(MAX_INSTRUCTIONS_CHARS);
  });

  it("the server's string_too_long refusal reads as too long", async () => {
    serve(prefs(), () =>
      HttpResponse.json(
        { detail: [{ type: "string_too_long", loc: ["body", "agent_preferences", "writer_preferences", "content"], msg: "String should have at most 2000 characters" }] },
        { status: 422 },
      ),
    );
    const user = userEvent.setup();
    const { writer } = await renderLoaded();

    await user.type(writer, "!");
    await user.click(document.body);

    expect(await screen.findByText("Not saved: keep it to 2,000 characters.")).toBeInTheDocument();
  });
});

it("a failed load shows no empty form to type into, and Retry brings the saved text", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  let failing = true;
  serve(prefs());
  server.use(http.get(URL, () => (failing ? HttpResponse.json({ detail: "down" }, { status: 500 }) : undefined)));
  const requests = captureRequests();
  renderWithAuth(<AIInstructionsSettings />);

  expect(await screen.findByRole("alert")).toHaveTextContent("Failed to load AI instructions");
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  failing = false;
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));

  const [, writer] = await screen.findAllByRole("textbox");
  expect(writer).toHaveValue("be brief");
  expect(await puts(requests)).toHaveLength(0);
});
