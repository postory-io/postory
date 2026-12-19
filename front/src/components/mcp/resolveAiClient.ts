import type { BrandKey } from "./aiClientBrands";

/**
 * Which AI app a self-declared OAuth `client_name` is, for its logo and label.
 *
 * The name is whatever the client registered with (DCR), e.g.
 * "Claude Code (postory-local)" — the parenthetical is the server name the
 * user gave Postory in that app, so it is dropped from the label. Matching is
 * case-insensitive on words, with `-`, `_` and `.` read as spaces, so
 * "claude-code" and "Claude Code" are the same app.
 *
 * Rules run in order: a more specific product sits above the family it belongs
 * to (Claude Code before Claude, Gemini CLI before Gemini, Codex before
 * OpenAI). A known app is labelled by its product name, not by what it typed;
 * an unknown one keeps its own name (minus the parenthetical) on the MCP mark,
 * and no name at all reads `fallbackLabel`.
 *
 * Self-declared means unverified: the label and logo say what the app CALLS
 * itself, never that Postory checked it.
 */
export interface ResolvedAiClient {
  brandKey: BrandKey;
  label: string;
  /** False when the name matched no known app (MCP mark, raw name). */
  known: boolean;
}

interface Rule {
  brandKey: BrandKey;
  label: string;
  pattern: RegExp;
}

const RULES: Rule[] = [
  { brandKey: "claudeCode", label: "Claude Code", pattern: /\bclaude ?code\b/ },
  { brandKey: "codex", label: "Codex", pattern: /\bcodex\b/ },
  { brandKey: "chatgpt", label: "ChatGPT", pattern: /\bchat ?gpt\b|\bopenai\b/ },
  { brandKey: "geminiCli", label: "Gemini CLI", pattern: /\bgemini ?cli\b/ },
  // Gemini's custom apps register as "Google" (redirect
  // *.googleusercontent.com).
  { brandKey: "gemini", label: "Gemini", pattern: /\bgemini\b|\bgoogle\b/ },
  { brandKey: "grokBuild", label: "Grok Build", pattern: /\bgrok ?build\b/ },
  { brandKey: "grokBot", label: "Grok Bot", pattern: /\bgrok ?bot\b/ },
  { brandKey: "grok", label: "Grok", pattern: /\bgrok\b|\bxai\b/ },
  { brandKey: "cursor", label: "Cursor", pattern: /\bcursor\b/ },
  {
    brandKey: "vscode",
    label: "VS Code",
    pattern: /\bvs ?code\b|\bvisual studio code\b|\bcopilot\b/,
  },
  { brandKey: "windsurf", label: "Windsurf", pattern: /\bwindsurf\b|\bcodeium\b/ },
  { brandKey: "openclaw", label: "OpenClaw", pattern: /\bopen ?claw\b/ },
  { brandKey: "make", label: "Make", pattern: /\bmake(?:\.com)?\b/ },
  { brandKey: "zapier", label: "Zapier", pattern: /\bzapier\b/ },
  { brandKey: "n8n", label: "n8n", pattern: /\bn8n\b/ },
  { brandKey: "claude", label: "Claude", pattern: /\bclaude\b|\banthropic\b/ },
];

/** " (postory-local)" and the like, once, at the very end. */
const TRAILING_PARENTHETICAL = /\s*\([^()]*\)\s*$/;

export const AI_APP_FALLBACK_LABEL = "AI app";

export function resolveAiClient(
  clientName: string | null | undefined,
  fallbackLabel: string = AI_APP_FALLBACK_LABEL,
): ResolvedAiClient {
  const raw = (clientName ?? "").trim();
  const stripped = raw.replace(TRAILING_PARENTHETICAL, "").trim();
  const normalised = stripped
    .toLowerCase()
    .replace(/[-_.]+/g, " ")
    .replace(/\s+/g, " ");

  if (normalised) {
    const rule = RULES.find(({ pattern }) => pattern.test(normalised));
    if (rule) return { brandKey: rule.brandKey, label: rule.label, known: true };
  }
  return { brandKey: "mcp", label: stripped || fallbackLabel, known: false };
}
