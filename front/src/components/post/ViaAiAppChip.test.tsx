import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderWithProviders } from "@/test/render";

import { ViaAiAppChip } from "./ViaAiAppChip";

describe("ViaAiAppChip", () => {
  it("names the AI app that wrote the draft, with its logo", () => {
    renderWithProviders(
      <ViaAiAppChip createdVia="mcp" clientKind="ai_app" clientLabel="Claude Code (postory-local)" />,
    );
    expect(screen.getByTestId("via-ai-app-chip")).toHaveTextContent("via Claude Code");
    expect(screen.getByTestId("ai-client-logo")).toHaveAttribute("data-brand", "claudeCode");
  });

  it("reads 'via AI agent' on the MCP mark when the app is unknown", () => {
    renderWithProviders(<ViaAiAppChip createdVia="mcp" clientLabel={null} />);
    expect(screen.getByTestId("via-ai-app-chip")).toHaveTextContent("via AI agent");
    expect(screen.getByTestId("ai-client-logo")).toHaveAttribute("data-brand", "mcp");
  });

  it("names an API key by its kind and name, never a brand matched from the name", () => {
    renderWithProviders(<ViaAiAppChip createdVia="mcp" clientKind="api_key" clientLabel="n8n" />);
    expect(screen.getByTestId("via-ai-app-chip")).toHaveTextContent(/^via API key · n8n$/);
    expect(screen.getByTestId("ai-client-logo")).toHaveAttribute("data-brand", "mcp");
  });

  it("names a REST write whose grant is gone as an API key", () => {
    renderWithProviders(<ViaAiAppChip createdVia="api" />);
    expect(screen.getByTestId("via-ai-app-chip")).toHaveTextContent(/^via API key$/);
  });

  it("renders nothing for a post not written over MCP", () => {
    renderWithProviders(<ViaAiAppChip createdVia="web" clientKind="ai_app" clientLabel="Claude" />);
    expect(screen.queryByTestId("via-ai-app-chip")).not.toBeInTheDocument();
  });
});
