import { describe, expect, it } from "vitest";

import { resolveAiClient } from "./resolveAiClient";

describe("resolveAiClient", () => {
  it.each([
    ["Claude Code (postory-local)", "claudeCode", "Claude Code"],
    ["claude-code", "claudeCode", "Claude Code"],
    ["CLAUDECODE", "claudeCode", "Claude Code"],
    ["Claude", "claude", "Claude"],
    ["Claude Desktop", "claude", "Claude"],
    ["claude.ai", "claude", "Claude"],
    ["Anthropic MCP connector", "claude", "Claude"],
    ["ChatGPT", "chatgpt", "ChatGPT"],
    ["OpenAI (postory)", "chatgpt", "ChatGPT"],
    ["codex-mcp-client", "codex", "Codex"],
    ["OpenAI Codex", "codex", "Codex"],
    ["Gemini CLI", "geminiCli", "Gemini CLI"],
    ["gemini-cli-mcp-client", "geminiCli", "Gemini CLI"],
    ["Google Gemini", "gemini", "Gemini"],
    ["Google", "gemini", "Gemini"],
    ["Grok", "grok", "Grok"],
    ["xAI Grok Build", "grokBuild", "Grok Build"],
    ["Grok Bot", "grokBot", "Grok Bot"],
    ["Cursor", "cursor", "Cursor"],
    ["Visual Studio Code", "vscode", "VS Code"],
    ["GitHub Copilot", "vscode", "VS Code"],
    ["vscode", "vscode", "VS Code"],
    ["Windsurf", "windsurf", "Windsurf"],
    ["OpenClaw", "openclaw", "OpenClaw"],
    ["Make MCP Client", "make", "Make"],
    ["Zapier MCP Client", "zapier", "Zapier"],
    ["n8n MCP Client", "n8n", "n8n"],
  ])("%s → %s", (name, brandKey, label) => {
    expect(resolveAiClient(name)).toEqual({ brandKey, label, known: true });
  });

  it("keeps an unknown app's own name, minus the parenthetical, on the MCP mark", () => {
    expect(resolveAiClient("Acme Agent (postory-local)")).toEqual({
      brandKey: "mcp",
      label: "Acme Agent",
      known: false,
    });
  });

  it("does not match a brand inside another word", () => {
    expect(resolveAiClient("Precursor").brandKey).toBe("mcp");
    expect(resolveAiClient("Claudette").brandKey).toBe("mcp");
  });

  it.each([null, undefined, "", "   ", "(postory-local)"])(
    "reads the fallback label for no name (%s)",
    (name) => {
      expect(resolveAiClient(name)).toEqual({ brandKey: "mcp", label: "AI app", known: false });
      expect(resolveAiClient(name, "ШІ-застосунок").label).toBe("ШІ-застосунок");
    },
  );
});
