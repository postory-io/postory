/**
 * Settings → Connectors dialogs: the custom connector asks for a name before
 * anything is sent; the tool review reads the connection's detail and shows each changed field,
 * what was approved beside what the server says now, and the tools added and removed.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import type { ToolConnection } from "@/services/toolConnectors";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { screen, userEvent, within } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { CustomConnectorDialog } from "./CustomConnectorDialog";
import { ToolReviewDialog } from "./ToolReviewDialog";

const tool = (name: string, extra = {}) => ({
  name, description: `${name} does it`, read_only: false, destructive: false, policy: "ask", hash: "h",
  input_schema_json: "{}", input_schema_truncated: false, annotations_json: "{}", annotations_truncated: false, ...extra,
});

const CONNECTION = {
  id: "c1", name: "My CRM", provider_slug: "custom", chat_slug: "my-crm", server_url: "https://crm.example/mcp", status: "review",
  enabled: false, auth_kind: "api_key", tools: [], pending_tools: [], review: { added: ["export"], removed: ["purge"], changed: ["search"] },
  created_at: "2026-12-02T10:00:00Z", updated_at: "2026-12-02T11:00:00Z",
} as unknown as ToolConnection;

describe("CustomConnectorDialog", () => {
  it("an empty name is asked for inline and nothing is sent", async () => {
    const onSubmit = vi.fn(async () => {});
    renderWith(<CustomConnectorDialog open onOpenChange={vi.fn()} onSubmit={onSubmit} />, { auth: { user: makeUser() } });
    await userEvent.type(screen.getByTestId("tool-connector-custom-url"), "https://crm.example/mcp");
    await userEvent.click(screen.getByTestId("tool-connector-custom-submit"));
    expect(screen.getByTestId("tool-connector-custom-name-error")).toHaveTextContent("Enter a name for this connector.");
    expect(screen.getByTestId("tool-connector-custom-name")).toHaveAttribute("aria-invalid", "true");
    expect(onSubmit).not.toHaveBeenCalled();
    await userEvent.type(screen.getByTestId("tool-connector-custom-name"), "My CRM");
    await userEvent.click(screen.getByTestId("tool-connector-custom-submit"));
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ name: "My CRM", url: "https://crm.example/mcp" }));
  });
});

describe("ToolReviewDialog", () => {
  it("shows each changed field old beside new, schemas as JSON text, and the added and removed tools", async () => {
    server.use(http.get(api("/api/tool-connectors/connections/c1"), () => HttpResponse.json({
      ...CONNECTION,
      tools: [tool("search"), tool("purge", { destructive: true })],
      pending_tools: [tool("search"), tool("export")],
      review: {
        added: ["export"], removed: ["purge"], changed: ["search"],
        changes: [{ name: "search", fields: [
          { field: "description", old: "Find records", new: "Find and update records", old_truncated: false, new_truncated: false },
          { field: "input_schema", old: '{\n  "q": "string"\n}', new: '{\n  "q": "string",\n  "update": "object"\n}', old_truncated: false, new_truncated: true },
        ] }],
      },
    })));
    renderWith(
      <ToolReviewDialog connection={CONNECTION} onOpenChange={vi.fn()} onApprove={vi.fn(async () => {})} onKeepDisabled={vi.fn(async () => {})} />,
      { auth: { user: makeUser() } },
    );
    const fields = await screen.findAllByTestId("tool-review-field");
    expect(fields.map((f) => f.getAttribute("data-field"))).toEqual(["description", "input_schema"]);
    expect(within(fields[0]).getByTestId("tool-review-before")).toHaveTextContent("Find records");
    expect(within(fields[0]).getByTestId("tool-review-after")).toHaveTextContent("Find and update records");
    expect(within(fields[1]).getByTestId("tool-review-after").querySelector("pre")?.textContent).toContain('"update": "object"');
    expect(within(fields[1]).getByTestId("tool-review-after")).toHaveTextContent("Cut at 8 KB.");
    const items = screen.getAllByTestId("tool-review-item").map((i) => `${i.getAttribute("data-change")}:${i.textContent?.split(" ")[0]}`);
    expect(items).toEqual(expect.arrayContaining([expect.stringMatching(/^added:export/), expect.stringMatching(/^removed:purge/)]));
    expect(screen.getByTestId("tool-review-approve")).toBeEnabled();
  });

  it("a failed read says so with Retry, and Approve waits", async () => {
    server.use(http.get(api("/api/tool-connectors/connections/c1"), () => HttpResponse.json({ detail: "x" }, { status: 500 })));
    renderWith(
      <ToolReviewDialog connection={CONNECTION} onOpenChange={vi.fn()} onApprove={vi.fn(async () => {})} onKeepDisabled={vi.fn(async () => {})} />,
      { auth: { user: makeUser() } },
    );
    expect(await screen.findByTestId("tool-review-failed")).toHaveTextContent("Couldn’t load the changes.");
    expect(screen.getByTestId("tool-review-approve")).toBeDisabled();
  });
});
