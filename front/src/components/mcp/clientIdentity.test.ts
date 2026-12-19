import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import enMessages from "@/locales/en.json";

import { kindFromCreatedVia, resolveClient } from "./clientIdentity";

const intl = () =>
  createIntl({
    locale: "en",
    messages: enMessages as Record<string, string>,
    onError: (err) => { throw err; },
  });

describe("resolveClient", () => {
  it("words a key's kind before its name, on the MCP mark", () => {
    expect(resolveClient({ kind: "api_key", label: "n8n" }, intl())).toEqual({ brandKey: "mcp", label: "API key · n8n", known: false });
    expect(resolveClient({ kind: "api_key", label: " " }, intl()).label).toBe("API key");
  });

  it("resolves an AI app by its self-declared name", () => {
    expect(resolveClient({ kind: "ai_app", label: "Claude Code (x)" }, intl())).toMatchObject({ brandKey: "claudeCode", label: "Claude Code" });
    expect(resolveClient({ kind: null, label: null }, intl(), "")).toMatchObject({ brandKey: "mcp", label: "" });
  });
});

describe("kindFromCreatedVia", () => {
  it("knows a key only from api", () => {
    expect(kindFromCreatedVia("api")).toBe("api_key");
    expect(kindFromCreatedVia("mcp")).toBeNull();
  });
});
