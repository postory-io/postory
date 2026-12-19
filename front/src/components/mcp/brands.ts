/**
 * The connect guide's own use of the AI client marks: which guide section shows
 * which mark, and the hero's "Works with" lineup.
 *
 * The marks themselves (glyphs, colours) live in
 * `components/mcp/aiClientBrands.ts`, shared with the app's in-product
 * surfaces, so a client's logo is chosen once.
 */
import type { BrandKey } from "@/components/mcp/aiClientBrands";

/** Guide section id (`McpClient.id`) → its mark. */
export const CLIENT_BRAND: Record<string, BrandKey> = {
  "claude-web": "claude",
  "claude-desktop": "claude",
  "claude-code": "claudeCode",
  "chatgpt-web": "chatgpt",
  "chatgpt-desktop": "chatgpt",
  "codex-cli": "codex",
  "gemini-web": "gemini",
  "gemini-cli": "geminiCli",
  grok: "grok",
  "grok-build": "grokBuild",
  "grok-bot": "grokBot",
  cursor: "cursor",
  "vscode-copilot": "vscode",
  windsurf: "windsurf",
  openclaw: "openclaw",
  "claude-cowork": "claude",
  perplexity: "perplexity",
  "kimi-code": "kimi",
  "hermes-agent": "hermesAgent",
  make: "make",
  zapier: "zapier",
  n8n: "n8n",
  "any-other-client": "mcp",
};

/** Unique marks for a run of clients, in order — one per product, not per surface. */
export function brandsFor(clientIds: string[]): BrandKey[] {
  const keys = clientIds
    .map((id) => CLIENT_BRAND[id])
    .filter((key): key is BrandKey => Boolean(key));
  return [...new Set(keys)];
}

/**
 * The row shown to a person deciding whether to connect: one tile per product,
 * each jumping to that product's first guide section. The catch-all chip
 * follows it.
 *
 * Read by the hero's "Works with" and by the workspace's empty state, so the
 * lineup is chosen once.
 *
 * The editors are deliberately absent. VS Code and
 * Windsurf still have full guide sections — a developer who wants them finds
 * them — but a row that opens with Claude and ChatGPT and ends in two IDEs
 * reads as a developer tool, which is not who this is for.
 */
export const HERO_AGENTS: { brand: BrandKey; href: string }[] = [
  { brand: "claude", href: "#claude-web" },
  { brand: "claudeCode", href: "#claude-code" },
  { brand: "chatgpt", href: "#chatgpt-web" },
  { brand: "codex", href: "#codex-cli" },
  { brand: "gemini", href: "#gemini-web" },
  { brand: "grok", href: "#grok" },
  { brand: "cursor", href: "#cursor" },
];

export const AUTOMATION_AGENTS: { brand: BrandKey; href: string }[] = [
  { brand: "make", href: "#make" },
  { brand: "zapier", href: "#zapier" },
  { brand: "n8n", href: "#n8n" },
];

export const ANY_CLIENT_HREF = "#any-other-client";
