import { describe, expect, it } from "vitest";
import { safeMcpCallback } from "./mcpCallback";

describe("MCP OAuth callback navigation", () => {
  it.each([
    "javascript:void(document.documentElement.dataset.probe=1)//?error=access_denied",
    "data:text/html,hello", "file:///tmp/code", "vbscript:msgbox(1)",
    " javaScript:alert(1)", "java\nscript:alert(1)",
    "https:\\evil.example/callback", "https://example.com/cb#fragment",
    "https://user:pass@example.com/cb", "https://@example.com/cb", "http://evil.example/cb",
    "http://localhost.evil.example/cb", "http://127.1/cb", "http://0x7f000001/cb",
    "//example.com/cb", "https://example.com/\u0000callback", "http://[::1]:0/cb",
    "cursor://anysphere.cursor-mcp/oauth/callbacks?code=x", "cursor://evil/oauth/callback?code=x",
    "grokbot://mcp.evil/oauth/callback", "grokbot://mcp/oauth/callback#x", "vscode://mcp/oauth/callback",
  ])("does not navigate to %s", (url) => {
    const callback = safeMcpCallback(url);
    expect(callback).toBeNull();
  });

  it.each([
    "https://claude.ai/api/mcp/auth_callback?code=safe&state=test",
    "https://chatgpt.com/connector_platform/oauth_redirect?error=access_denied",
    "http://localhost:19999/callback?code=test", "http://127.0.0.1:1234/cb",
    "http://[::1]:4321/cb?code=test",
    "cursor://anysphere.cursor-mcp/oauth/callback?code=test&state=s",
    "grokbot://mcp/oauth/callback?error=access_denied",
  ])("keeps supported callback %s", (url) => {
    expect(safeMcpCallback(url)).toBe(url);
  });
});
