/**
 * Connectors in the composer, as the elements: `@` lists the ready ones and
 * searches them by name; a pick puts `@slug` in the text in colour; the Connectors popover's choice is
 * what the text names — a row adds or takes out its `@slug`, its count is the connectors named; one
 * that needs Settings is not offered; a chat whose agent takes none has no `@` menu.
 */
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ComposerToolConnectorsContext } from "@/components/chat/composer/composerToolConnectors";
import { useChatInputState } from "@/hooks/useChatInputState";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { ChatInput } from "./ChatInput";

vi.mock("@/hooks/useAccessState", () => ({ useAccessState: () => ({ state: "active", isReadOnly: false, plan: "pro", planFirst: () => false }) }));

const conn = (id: string, name: string, slug: string, extra = {}) => ({
  id, name, provider_slug: slug, chat_slug: slug === "custom" ? "acme-crm" : slug, server_url: `https://${slug}.example/mcp`, status: "connected", enabled: true, auth_kind: "oauth",
  tools: [{ name: "search", description: "Search", read_only: true, destructive: false, policy: "always", hash: "h" }],
  review: null, pending_tools: null, last_error_code: null, ...extra,
});
const NOTION = conn("c-notion", "Notion", "notion");
const CRM = conn("c-crm", "Acme CRM", "custom");
const TRELLO = conn("c-trello", "Trello", "trello", { status: "reconnect" });

function Composer({ available = true }: { available?: boolean }) {
  const state = useChatInputState({ scope: "posts" });
  return (
    <ComposerToolConnectorsContext.Provider value={{ available }}>
      <ChatInput {...state} simple modeSlug="auto" onSubmit={async () => {}} />
    </ComposerToolConnectorsContext.Provider>
  );
}

const ANNA = {
  id: "e-anna", slug: "anna", name: "Anna", category: "character", text: "Our mascot", images: [], order: 0, last_used_at: null,
  created_at: "2026-12-01T08:00:00Z", updated_at: "2026-12-01T08:00:00Z",
};

async function mount(available = true, elements: unknown[] = []) {
  server.use(
    http.get(api("/api/elements"), () => HttpResponse.json({ items: elements, limit: 100 })),
    http.get(api("/api/skills"), () => HttpResponse.json({ skills: [], limit: 50 })),
    http.get(api("/api/tool-connectors/connections"), () => HttpResponse.json({ connections: [NOTION, CRM, TRELLO], limit: 10 })),
  );
  renderWith(<Composer available={available} />, { auth: { user: makeUser() }, referenceData: true });
  return (await screen.findByTestId("chat-composer")) as HTMLTextAreaElement;
}

beforeEach(() => {
  setNetworksCatalog(networksCatalog());
});

describe("the @ menu", () => {
  it("@ lists the ready connectors, letters search them; one needing Settings is not offered", async () => {
    const field = await mount();
    await userEvent.type(field, "Use @");
    const menu = await screen.findByTestId("connector-menu");
    expect(within(menu).getAllByRole("option").map((o) => o.textContent)).toEqual([
      expect.stringContaining("@notion"), expect.stringContaining("@acme-crm"),
    ]);
    await userEvent.type(field, "cr");
    expect(within(screen.getByTestId("connector-menu")).getAllByRole("option")).toHaveLength(1);
    await userEvent.type(field, "{Backspace}{Backspace}trel");
    expect(screen.queryByTestId("connector-menu")).toBeNull();
    // An address is no query.
    await userEvent.clear(field);
    await userEvent.type(field, "me@");
    expect(screen.queryByTestId("connector-menu")).toBeNull();
  });

  it("a pick puts @slug in the text in colour; the Connectors popover reads it from the text", async () => {
    const field = await mount();
    await userEvent.type(field, "Read @no");
    await screen.findByTestId("connector-menu");
    await userEvent.keyboard("{Enter}");
    expect(field).toHaveValue("Read @notion ");
    expect(within(screen.getByTestId("skill-text-mirror")).getByText("@notion")).toBeInTheDocument();
    expect(screen.getByTestId("context-selector")).toHaveAccessibleName("Connectors: 1 on");
    await userEvent.click(screen.getByTestId("context-selector"));
    expect(await screen.findByRole("checkbox", { name: /^Notion/ })).toBeChecked();
    // It offers only the ready ones.
    expect(screen.queryByRole("checkbox", { name: /^Trello/ })).toBeNull();
  });

  it("a row adds its @slug to the text and takes every one of it out; the count follows the text", async () => {
    const field = await mount();
    await userEvent.type(field, "Plan from");
    await userEvent.click(screen.getByTestId("context-selector"));
    await userEvent.click(await screen.findByRole("checkbox", { name: /^Acme CRM/ }));
    expect(field).toHaveValue("Plan from @acme-crm ");
    await userEvent.click(screen.getByRole("checkbox", { name: /^Notion/ }));
    expect(field).toHaveValue("Plan from @acme-crm @notion ");
    await waitFor(() => expect(screen.getByTestId("context-selector")).toHaveAccessibleName("Connectors: 2 on"));
    await userEvent.click(screen.getByRole("checkbox", { name: /^Acme CRM/ }));
    expect(field).toHaveValue("Plan from @notion ");
    expect(screen.getByRole("checkbox", { name: /^Acme CRM/ })).not.toBeChecked();
    // Typed by hand, it is chosen too.
    await userEvent.type(field, "and @acme-crm ");
    if (!screen.queryByTestId("context-panel")) await userEvent.click(screen.getByTestId("context-selector"));
    expect(await screen.findByRole("checkbox", { name: /^Acme CRM/ })).toBeChecked();
    expect(screen.getByTestId("context-selector")).toHaveAccessibleName("Connectors: 2 on");
  });

  it("lists the user's elements first, then the connectors; an element's pick puts its @slug", async () => {
    const field = await mount(true, [ANNA]);
    await userEvent.click(screen.getByTestId("composer-elements"));
    await within(await screen.findByTestId("elements-gallery")).findByRole("checkbox", { name: "Add Anna" });
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByTestId("elements-gallery")).toBeNull());
    await userEvent.type(field, "Draw @");
    const menu = await screen.findByTestId("connector-menu");
    expect(within(menu).getAllByRole("option").map((o) => o.textContent)).toEqual([
      expect.stringContaining("@anna"), expect.stringContaining("@notion"), expect.stringContaining("@acme-crm"),
    ]);
    const text = menu.textContent ?? "";
    expect(text.indexOf("Elements")).toBeGreaterThan(-1);
    expect(text.indexOf("Elements")).toBeLessThan(text.indexOf("Connectors"));
    await userEvent.type(field, "an{Enter}");
    expect(field).toHaveValue("Draw @anna ");
    expect(within(screen.getByTestId("skill-text-mirror")).getByText("@anna")).toBeInTheDocument();
  });

  it("a chat whose agent takes no connectors has no @ menu", async () => {
    const field = await mount(false);
    await userEvent.type(field, "Use @");
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByTestId("connector-menu")).toBeNull();
  });
});
